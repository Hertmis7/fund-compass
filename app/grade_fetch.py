"""受控并发获取天天基金全市场风险等级，单条校验后写入本地进度。"""
import threading
import time
import json
import re
from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import requests
import funddata as fd

LOG=Path(__file__).resolve().with_name('评级记录.jsonl')
LOCAL=threading.local()
LOCK=threading.Lock()
GATE=threading.Lock()
NEXT=0.0

def read_log():
    rows={}
    if LOG.exists():
        with LOG.open(encoding='utf8') as f:
            for line in f:
                try:
                    item=json.loads(line)
                    if isinstance(item,dict) and re.fullmatch('[0-9]{6}',item.get('c','')) and item.get('time'):
                        rows[item['c']]=item
                except (ValueError,TypeError):pass
    return rows

def query(c):
    global NEXT
    if not re.fullmatch('[0-9]{6}',c):raise ValueError('基金代码不合法')
    if not hasattr(LOCAL,'s'):
        LOCAL.s=requests.Session()
        LOCAL.s.headers.update(fd.HEADERS)
    with GATE:
        now=time.monotonic()
        time.sleep(max(0,NEXT-now))
        NEXT=time.monotonic()+.16
    item={'c':c,'time':datetime.now().isoformat(timespec='seconds'),'status':'network','grade':0}
    try:
        resp=LOCAL.s.get('https://j5.dfcfw.com/sc/tfs/qt/v2.0.1/'+c+'.json',timeout=(9,16))
        if resp.status_code in (403,429,503):
            item.update(status='limited',http=resp.status_code)
            return item
        if resp.status_code in (404,410):
            item.update(status='absent',http=resp.status_code)
            return item
        resp.raise_for_status()
        raw=resp.content.decode('utf-8-sig')
        doc=json.loads(raw)
        entry=doc.get('JJXQ') or {}
        data=entry.get('Datas') or {}
        if not isinstance(data,dict) or data.get('FCODE')!=c or entry.get('Success') is False or str(entry.get('ErrorCode','0')) not in ('0','None'):
            item['status']='invalid'
        else:
            grade=fd.level(data.get('RISKLEVEL'))
            item.update(grade=grade,status='ok' if grade else 'unrated',
                        name=data.get('SHORTNAME') or '',day=fd.valid_day(data.get('FSRQ')),
                        born=fd.valid_day(data.get('ESTABDATE')))
            # 同一份响应的历史指标单列存放，不用来推算评级。
            try:
                more=fd.risk_data(c,raw)
                if more.get('x') and any(v is not None for v in more['v']+more['m']):
                    item['metrics']={k:more[k] for k in ('x','m','v','r','index')}
            except (ValueError,TypeError,KeyError,AttributeError):pass
    except requests.RequestException:pass
    except (ValueError,TypeError,AttributeError,KeyError):item.update(status='invalid')
    return item

def run(codes,callback,stop=None,workers=6,attempts=2):
    # 单一写入者、有限任务队列。限流和连续网络故障时停止本轮。
    stop=stop or threading.Event()
    todo=list(dict.fromkeys(codes))
    bad=0
    with LOCK:
        if LOG.exists() and LOG.stat().st_size:
            with LOG.open('rb') as f:
                f.seek(-1,2)
                incomplete=f.read(1)!=b'\n'
            if incomplete:
                with LOG.open('a',encoding='utf8') as f:f.write('\n')
        with LOG.open('a',encoding='utf8',newline='\n') as log,ThreadPoolExecutor(max_workers=workers) as pool:
            for attempt in range(attempts):
                if not todo or stop.is_set():break
                if attempt and stop.wait(4):break
                it=iter(todo)
                todo=[]
                jobs=set()
                reason=''
                while True:
                    while len(jobs)<workers and not reason and not stop.is_set():
                        c=next(it,None)
                        if not c:break
                        jobs.add(pool.submit(query,c))
                    if not jobs:break
                    done,jobs=wait(jobs,return_when=FIRST_COMPLETED)
                    for job in done:
                        item=job.result()
                        state=item['status']
                        if state=='limited':reason='来源限制了请求，本轮暂停'
                        if state in ('network','invalid'):
                            todo.append(item['c'])
                            bad+=1
                            if bad>=18 and not reason:reason='连续请求失败，本轮暂停'
                        else:bad=0
                        log.write(fd.dump(item)+'\n')
                        log.flush()
                        callback(item)
                if reason:return reason
    return '已暂停' if stop.is_set() else ''

