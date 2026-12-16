"""本机更新调度、评级增量合并、异常恢复。进程退出后不注册常驻任务。"""
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
import json
import re
import threading
import time
import uuid

import funddata as fd
import grade_fetch as gf

SETTINGS=Path(__file__).resolve().with_name('更新状态.json')
WHY={'absent':'单只资料暂缺','network':'网络请求失败','invalid':'单只资料未通过校验',
     'mismatch':'基金身份待核对','unrated':'来源未给出有效等级','limited':'来源暂时限制访问'}

def now():
    return datetime.now().isoformat(timespec='seconds')

def parsed(s):
    try:return datetime.fromisoformat(s)
    except (TypeError,ValueError):return datetime.min

def slots(t):
    # 按本地时间早晚各检查一次。错过多个时点也只需执行一次。
    am=t.replace(hour=8,minute=30,second=0,microsecond=0)
    pm=t.replace(hour=22,minute=0,second=0,microsecond=0)
    if t<am:return pm-timedelta(days=1),am
    if t<pm:return am,pm
    return pm,am+timedelta(days=1)

def read_json(path):
    try:
        obj=json.loads(path.read_text(encoding='utf8'))
        if isinstance(obj,dict):return obj
    except (OSError,ValueError):pass
    return {}

def identify(row,item):
    if not row or row['c']!=item.get('c'):return False
    name=fd.txt(item.get('name'))
    born=fd.valid_day(item.get('born'))
    if born and row.get('g'):return row['g']==born
    if name and row.get('n')==name:return True
    return not name or name==row.get('alt')

def apply_grade(row,item):
    # 代码相同而名称、成立日都不匹配时不继承评级。
    if not row or not item:return False
    t=item.get('time','')
    when=fd.valid_day(t[:10])
    if not when or when>date.today().isoformat() or when<row.get('gradeDay',''):return False
    if t<row.get('gradeAttempt',''):return False
    state=item.get('status')
    if not identify(row,item):state='mismatch'
    oldgrade=row.get('grade')
    value=fd.level(item.get('grade'))
    row['gradeAttempt']=t
    if state=='ok' and value:
        fd.include_level(row,value,when,'单只资料')
        row.pop('gradeNote',None)
        metrics=item.get('metrics')
        if (isinstance(metrics,dict) and fd.valid_day(metrics.get('x')) and metrics['x']<=when
                and all(isinstance(metrics.get(k),list) and len(metrics[k])==n for k,n in (('m',3),('v',3),('r',8)))
                and all(a is None or isinstance(a,(int,float)) for k in ('m','v','r') for a in metrics[k])
                and all(v is None or 0<=v<=100 for v in metrics['m'])
                and all(v is None or v>=0 for v in metrics['v'])):
            fd.overlay(row,metrics)
        return not oldgrade
    row['gradeNote']=WHY.get(state,'尚未获取有效等级')
    return False

def merge_records(data,records,manual=None):
    rows={r['c']:r for r in data['rows']}
    for c,item in records.items():
        if c in rows:apply_grade(rows[c],item)
    for c,j in (manual or {}).items():
        if c not in rows or not isinstance(j,dict):continue
        r=rows[c]
        if j.get('born') and r['g'] and r['g']!=j['born']:continue
        if j.get('grade') and fd.valid_day(j.get('gradeDay')) and j['gradeDay']>=r.get('gradeDay',''):
            fd.include_level(r,j['grade'],j['gradeDay'],'单只资料')
            if j['gradeDay']>=r.get('gradeAttempt','')[:10]:r.pop('gradeNote',None)
        if (fd.valid_day(j.get('x')) and j['x']>=r['d'] and j['x']<=date.today().isoformat()
                and all(isinstance(j.get(k),list) and len(j[k])==n for k,n in (('m',3),('v',3),('r',8)))):
            fd.overlay(r,j)
    return rows

def summarize(data):
    rows=data['rows']
    missing=[r for r in rows if not r.get('grade')]
    days=Counter(r['d'] for r in rows if r['d'])
    latest=max(days,default='')
    return dict(total=len(rows),graded=len(rows)-len(missing),missing=len(missing),
                reasons=dict(Counter(r.get('gradeNote','尚未查询') for r in missing)),
                latest=latest,latestCount=days[latest],main=data['main'],
                checked=data.get('marketChecked',''),guide=data.get('guideChecked',''),
                bulk=data.get('bulkChecked',''),warning=data.get('marketWarning',''),
                rev=data.get('rev',''),lastFill=data.get('lastFill',''))

def save(data):
    data['rev']=uuid.uuid4().hex
    data['stamp']=datetime.now().strftime('%Y-%m-%d %H:%M')
    fd.save_page(fd.PAGE.read_text(encoding='utf8'),data)

class Engine:
    """串行提交新快照，网络任务在独立线程执行。"""
    def __init__(self,pack,get_manual):
        self.lock=threading.RLock()
        self.get_manual=get_manual
        self.prefs=read_json(SETTINGS)
        self.prefs.setdefault('auto',True)
        self.stop=threading.Event()
        self.activity=dict(busy=False,stage='idle',message='',ok=True,done=0,planned=0,filled=0,failed=0)
        self.pack=pack
        self.summary=summarize(pack)
        self.codes={r['c'] for r in pack['rows']}
        self.last_tick=0
        self.resumed=False
        self.prefs.setdefault('filledDay',pack.get('lastFill','')[:10])

    def persist(self):
        fd.replace_text(SETTINGS,fd.dump(self.prefs))

    def change(self,**kwargs):
        with self.lock:self.activity.update(kwargs)

    def report(self,message):
        self.change(message=message)

    def publish(self,pack):
        save(pack)
        with self.lock:
            self.pack=pack
            self.summary=summarize(pack)
            self.codes={r['c'] for r in pack['rows']}

    def status(self):
        with self.lock:
            t=datetime.now()
            last,nxt=slots(t)
            retry=parsed(self.prefs.get('retry'))
            if parsed(self.summary['checked'])<last and retry>t:nxt=min(nxt,retry)
            return dict(self.summary,**self.activity,auto=self.prefs['auto'],
                        paused=bool(self.prefs.get('paused')),
                        next=nxt.isoformat(timespec='minutes'),lastError=self.prefs.get('error',''),
                        canResume=bool(self.prefs.get('queue')))

    def set_auto(self,value):
        with self.lock:
            self.prefs['auto']=bool(value)
            self.persist()
            self.last_tick=0
        if value:self.tick()

    def pause(self):
        with self.lock:
            if self.activity['stage']=='fill' and self.activity['busy']:
                self.prefs['paused']=True
                self.stop.set()
                self.persist()
                self.report('正在保存进度，等待已发送的请求返回')

    def tick(self):
        if time.monotonic()-self.last_tick<40 and self.last_tick:return
        self.last_tick=time.monotonic()
        with self.lock:
            if self.activity['busy']:return
            t=datetime.now()
            if not self.resumed:
                self.resumed=True
                if self.prefs['auto'] and self.prefs.get('queue') and not self.prefs.get('paused') and parsed(self.prefs.get('fillRetry'))<=t:
                    self.start('resume')
                    return
            if not self.prefs['auto']:return
            last,_=slots(t)
            if parsed(self.summary['checked'])<last and parsed(self.prefs.get('retry'))<=t:
                self.start('auto')
            elif not self.prefs.get('paused') and parsed(self.prefs.get('fillRetry'))<=t:
                if self.prefs.get('queue'):self.start('resume')
                elif self.summary['missing'] and self.prefs.get('filledDay')!=str(t.date()):
                    self.start('missing')

    def start(self,mode):
        with self.lock:
            if self.activity['busy']:return False
            self.stop.clear()
            if mode in ('resume','missing'):
                self.prefs.pop('paused',None)
            self.activity=dict(busy=True,stage='market' if mode in ('refresh','auto') else 'fill',
                               message='正在准备更新',ok=False,done=0,planned=0,filled=0,failed=0)
            threading.Thread(target=self._run,args=(mode,),daemon=True).start()
            return True

    def targets(self,pack,mode):
        rows=pack['rows']
        queue=self.prefs.get('queue',[])
        if queue:
            # 仅跳过本轮已经得到有效评级的记录，网络失败的代码可以继续。
            order={c:i for i,c in enumerate(queue)}
            start=self.prefs.get('queueTime','')
            return sorted((r['c'] for r in rows if r['c'] in order and not (
                r.get('grade') and r.get('gradeAttempt','')>=start and not r.get('gradeNote'))),key=order.get)
        missing=[r['c'] for r in rows if not r.get('grade')]
        if mode in ('refresh','auto'):
            # 批量列表之外的既有评级分批复核，单次限制仅用于过期项，不限制新缺口。
            cutoff=(date.today()-timedelta(days=7)).isoformat()
            stale=sorted((r.get('gradeDay',''),r['c']) for r in rows
                         if r.get('grade') and r.get('gradeDay','')<=cutoff)
            missing.extend(c for _,c in stale[:700])
        return missing

    def _fill(self,pack,mode):
        records=gf.read_log()
        lookup=merge_records(pack,records,self.get_manual())
        targets=self.targets(pack,mode)
        self.change(stage='fill',planned=len(targets),message='正在核对风险等级')
        with self.lock:
            if not self.prefs.get('queueTime'):self.prefs['queueTime']=now()
            self.prefs['queue']=targets
            self.persist()
        done=set()
        failed=set()
        newly=0
        last=time.monotonic()
        def take(item):
            nonlocal newly,last
            c=item['c']
            done.add(c)
            row=lookup[c]
            if apply_grade(row,item):newly+=1
            if row.get('gradeNote'):failed.add(c)
            else:failed.discard(c)
            self.change(done=len(done),filled=newly,failed=len(failed),
                        message='正在保存本轮结果' if self.stop.is_set() else '正在核对风险等级')
            if time.monotonic()-last>75:
                self.publish(pack)
                last=time.monotonic()
        why=gf.run(targets,take,self.stop) if targets else ''
        pack['lastFill']=now()
        self.publish(pack)
        with self.lock:
            if why:
                self.prefs['queue']=[c for c in targets if c not in done or c in failed]
                self.prefs['fillRetry']=(datetime.now()+timedelta(hours=1)).isoformat(timespec='seconds')
            else:
                for key in ('queue','queueTime','fillRetry','paused'):self.prefs.pop(key,None)
                self.prefs['filledDay']=str(date.today())
                if not self.prefs.get('retry'):self.prefs.pop('error',None)
            self.persist()
        if why:return why+'，已保存进度'
        if not targets:return '当前没有待补评级'
        return f'核对 {len(done)} 份，补齐 {newly} 份，仍缺 {self.summary["missing"]} 份'

    def _run(self,mode):
        try:
            # 从磁盘另读候选版本，未通过校验的网络结果不能改动正在展示的版本。
            pack=fd.read_page()
            market=mode in ('auto','refresh')
            prefix=''
            if market:
                daily=parsed(pack.get('bulkChecked')).date()!=date.today()
                def publish_core(core):
                    merge_records(core,gf.read_log(),self.get_manual())
                    self.publish(core)
                pack,warning=fd.refresh(pack,self.report,persist=False,with_bulk=(mode=='refresh' or daily),publish_core=publish_core)
                merge_records(pack,gf.read_log(),self.get_manual())
                self.publish(pack)
                with self.lock:
                    self.prefs.pop('retry',None)
                    self.prefs.pop('error',None)
                    self.persist()
                prefix='市场数据已更新'+warning+'。'
            if market and self.prefs.get('paused'):
                msg='评级补查已暂停'
            elif market and self.prefs.get('queue') and mode=='auto' and parsed(self.prefs.get('fillRetry'))>datetime.now():
                msg='已保留补查进度，稍后自动重试'
            elif market and not self.prefs.get('queue') and not self.targets(pack,mode):
                msg='没有待补评级'
            else:msg=self._fill(pack,mode)
            self.change(ok=True,message=prefix+msg)
        except Exception as e:
            msg='更新未完成，保留已保存的数据。'
            if isinstance(e,ValueError):msg+=str(e)[:110]
            elif isinstance(e,OSError) and not isinstance(e,fd.requests.RequestException):
                msg+='请检查项目目录能否写入。'
            else:msg+='数据源暂不可用，稍后可重试。'
            with self.lock:
                self.prefs['error']=msg
                key='retry' if self.activity['stage']=='market' else 'fillRetry'
                self.prefs[key]=(datetime.now()+timedelta(minutes=30)).isoformat(timespec='seconds')
                try:self.persist()
                except OSError:pass
                self.change(ok=False,message=msg)
        finally:self.change(busy=False,stage='idle')

