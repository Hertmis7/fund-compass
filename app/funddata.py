"""基金名录、收益与风险资料。输入输出的百分数按百分点保存。"""
import base64
import gzip
import html
import json
import math
import os
import time
import uuid
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / '基金罗盘.html'
BEGIN, END = '<script type="text/plain" id="bundle">', '</script><!--FUND-->'
HEADERS = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/135.0.0.0 Safari/537.36',
           'Referer': 'https://fund.eastmoney.com/data/fundranking.html'}
RANK = 'https://fund.eastmoney.com/data/rankhandler.aspx?op=ph&dt={}&ft=all&gs=0&sc=1nzf&st=desc&pi=1&pn={}&dx=0'
URLS = {'names': 'https://fund.eastmoney.com/js/fundcode_search.js',
        'kf': RANK.format('kf',50000), 'fb': RANK.format('fb',3000), 'hb': RANK.format('hb',3000)}
PERIODS = ('Y','3Y','6Y','1N','3N','5N','JN','LN')
def dump(x):
    return json.dumps(x,ensure_ascii=False,separators=(',',':'),allow_nan=False)

def get(url, timeout=30):
    response = requests.get(url, headers=HEADERS, timeout=(13,timeout))
    response.raise_for_status()
    return response.content.decode('utf-8-sig')

def num(x):
    try:
        v = float(x)
        if math.isfinite(v):
            return round(v,4)
    except (TypeError,ValueError):
        pass
    return None

def txt(s):
    if s is None or s in ('--','---','-','暂无数据','无','暂无'): return ''
    return str(s).strip()

def valid_day(s):
    try: return date.fromisoformat(s).isoformat()
    except (TypeError,ValueError): return ''

def rank(s, key):
    match = re.search(r'datas:(\[.*?\]),allRecords:(\d+)',s,re.S)
    if not match: raise ValueError("基金榜单字段变化")
    records = json.loads(match[1])
    if len(records)!=int(match[2]) or len(records)<{'kf':18000,'fb':900,'hb':500}[key]:
        raise ValueError("基金榜单条数不足，保留前次数据")
    out = {}
    for item in records:
        cells = item.split(',')
        code = cells[0]
        if len(cells)!={'kf':25,'fb':23,'hb':26}[key] or code in out or not re.fullmatch(r'[0-9]{6}',code):
            raise ValueError('基金代码或收益列结构变化')
        ix = (8,9,10,11,13,24,14,15) if key=='kf' else (7,8,9,10,12,len(cells)-1,13,14)
        day = valid_day(cells[3])
        out[code] = dict(c=code,n=cells[1],p=cells[2],d=day,g=valid_day(cells[16 if key=='kf' else 15]),
                         unit=num(cells[4]) if key!='hb' else None,dailyPct=num(cells[6]) if key=='kf' and day else None,
                         r=[num(cells[i]) if day else None for i in ix],src=key)
    return out

def overview(s):
    # 不执行远程脚本，只解析数据数组。
    obj = json.loads(s.split('=',1)[1].strip().rstrip(';'))
    if len(obj)<20000: raise ValueError('基金目录不完整')
    return {r[0]:r for r in obj if re.fullmatch(r'[0-9]{6}',r[0])}

def profile(raw):
    def clean(s):
        return txt(' '.join(html.unescape(re.sub('<[^>]*>',' ',s)).split()))
    fields={m[1]:clean(m[2]) for m in re.finditer(r'<th>([^<]+)</th>\s*<td[^>]*>(.*?)(?:</td>|<th>|</tr>)',raw,re.S)}
    target = re.search('>投资目标</label>.*?<p>(.*?)</p>',raw,re.S)
    info = dict(target=clean(target[1]) if target else '',bench=fields.get('业绩比较基准',''),
                index=fields.get('跟踪标的',''),manager=fields.get('基金经理人',''),org=fields.get('基金管理人',''))
    return {k:v for k,v in info.items() if v and v!='该基金无跟踪标的'}

LEVEL_URL = 'https://fund.eastmoney.com/data/fundguideinfo_new.aspx?dt=1&pi=1&pn=30000'

def level(value):
    # 只接受天天基金明确给出的全市场风险等级，不按类型或波动率推算。
    value = str(value).strip()
    return int(value) if value in ('1','2','3','4','5') else 0

def levels_from_guide(text):
    data = json.JSONDecoder().raw_decode(text[text.index('['):])[0]
    count = re.search(r'allRecords:\s*(\d+)',text)
    if not count or len(data)!=int(count[1]) or len(data)<15000:
        raise ValueError('风险等级列表未取全')
    result = {}
    for record in data:
        fields = record.split(',')
        if len(fields)!=22 or not re.fullmatch(r'[0-9]{6}',fields[0]) or fields[0] in result:
            raise ValueError('风险等级字段或代码变化')
        result[fields[0]] = level(fields[6])
    if sum(bool(v) for v in result.values())<.9*len(data):raise ValueError('风险等级字段缺失')
    return result

def include_level(row,number,when,source):
    if level(number) and valid_day(when) and when>=row.get('gradeDay',''):
        row.update(grade=level(number),gradeDay=when,gradeSrc=source)
        if when>=row.get('gradeAttempt','')[:10]:row.pop('gradeNote',None)

def risk_data(code,raw):
    obj = json.loads(raw)
    def part(k,empty=None):
        item = obj.get(k) or {}
        if item.get('Success') is False or str(item.get('ErrorCode','0')) not in ('0','None'): return empty
        return item.get('Datas') or empty
    x = part('JJXQ',{})
    if x.get('FCODE')!=code: raise ValueError('代码不符')
    t = part('TSSJ',{})
    returns = {a['title']:num(a.get('syl')) for a in part('JDZF',[])}
    d = valid_day(x.get('FSRQ'))
    res = dict(born=valid_day(x.get('ESTABDATE')),grade=level(x.get('RISKLEVEL')),gradeDay=date.today().isoformat(),x=d,v=[num(t.get('STDDEV'+str(n))) for n in (1,3,5)],
               m=[num(t.get('MAXRETRA'+str(n))) for n in (1,3,5)],
               r=[returns.get(k) for k in PERIODS],index=txt(x.get('INDEXNAME')),org=txt(x.get('JJGS')))
    stock = (part('JJCC',{}).get('InverstPosition') or {}).get('fundStocks') or []
    pos = [[txt(a.get('GPJC')),num(a.get('JZBL'))] for a in stock if a.get('GPJC') and num(a.get('JZBL')) is not None]
    if pos:
        res.update(hold=pos[:10],report=valid_day(obj['JJCC'].get('Expansion')))
    return res

def history(raw):
    response=json.loads(raw)
    if response.get('result_code')!=0: raise ValueError('未取得净值')
    rows = response['data']['items']
    if not rows or not rows[0].get('percentage'):return []
    # 雪球披露日涨跌幅，避免将现金分红当成跌幅。保留原日期。
    values = [[valid_day(row['date']),num(row.get('percentage'))] for row in reversed(rows)]
    if any(not d or (i and d<=values[i-1][0]) for i,(d,_) in enumerate(values)):return []
    return values

def fetch_one(code,kind):
    if not re.fullmatch('[0-9]{6}',code): raise ValueError('无效代码')
    if kind=='info':
        raw=get(f'https://fundf10.eastmoney.com/jbgk_{code}.html')
        if code not in raw or '业绩比较基准' not in raw: raise ValueError('资料暂缺')
        return dict(profile(raw),fetched=date.today().isoformat())
    if kind=='risk':
        return risk_data(code,get(f'https://j5.dfcfw.com/sc/tfs/qt/v2.0.1/{code}.json'))
    if kind=='hist':
        import series
        return series.fetch(code,1300)
    raise ValueError('不支持的类型')

def overlay(row,j):
    include_level(row,j.get('grade'),j.get('gradeDay'),'单只资料')
    # 单只资料净值日早于排行时不覆盖排行，保留风险卡片对应的净值日。
    if row['k']=='REIT' or not j.get('x') or j['x']<row['d']:return
    if (not row.get('b') and row.get('x','')>j['x']) or (row.get('b') and j['x']<row.get('x','')):return
    if not any(a is not None for a in j['v']+j['m']):return
    # 同日收益若出现偏差，保留榜单收益并提示复核。跨境产品的两路资料可能分批发布。
    row.pop('diff',None)
    if j['x']==row['d'] and any(a is not None and b is not None and abs(a-b)>.05 for a,b in zip(row['r'],j['r'])):
        row['diff']=True
    if j['x']>row['d'] and any(x is not None for x in j['r']):
        row['d']=j['x']
        row['r']=j['r']
    elif j['x']==row['d'] and not row.get('diff'):
        row['r']=[a if a is not None else b for a,b in zip(row['r'],j['r'])]
    for field in ('m','v'):
        if not row['b'] and row['x']==j['x']:
            row[field]=[a if a is not None else b for a,b in zip(j[field],row[field])]
        else:row[field]=j[field][:]
    row.update(b=False,x=j['x'])
    if j.get('index'):row['i']=j['index']

def same_share(a,b):
    if a['g'] and b['g']:return a['g']==b['g']
    return a['n']==b['n'] or (bool(a['l']) and a['l']==b.get('l'))

def assemble(texts,market,bulk,extras,previous=None,ratings=None):
    names=overview(texts['names'])
    listings={i['code']:i for i in market}
    records={}
    for key in ('kf','hb','fb'):
        group=rank(texts[key],key)
        if group.keys() & records.keys():raise ValueError('不同排行出现同码记录，已保留原版本')
        records.update(group)
    # 先核对原始来源，再逐条保留晚于本次披露的数据，不能让缓存掩盖整体日期倒退。
    rawdays=Counter(r['d'] for r in records.values() if r['d'])
    if not rawdays:raise ValueError('本次未收到有效的净值日')
    main,count=rawdays.most_common(1)[0]
    if count<11000 or (previous and main<previous['main']):
        raise ValueError('本次主净值日期倒退或数据不完整，已保留原版本')
    if max(rawdays)>date.today().isoformat():raise ValueError('出现未来净值日，未替换旧版本')
    retained=0
    for code,item in listings.items():
        if code not in records:
            records[code]=dict(c=code,n=names.get(code,['','',item['name']])[2],p='',d='',g='',r=[None]*8,src='list')
    prev={a['c']:a for a in (previous or {}).get('rows',[])}
    for code,row in records.items():
        rankday=row['d']
        item=listings.get(code,{})
        typ=names.get(code,['','','',''])[3] or '未分类'
        kind=item.get('kind','')
        # 上市状态优先按交易所代码判断。未命中交易所的 ETF 排行记录单列。
        side=item.get('market','?' if row['src']=='fb' else 'OTC')
        idx=txt(item.get('index'))
        row.update(t='REITs' if kind=='REIT' else typ,k=kind,s=side,i=idx,l=item.get('listed',''),alt=item.get('name',''),
                   m=[None]*3,v=[None]*3,x='',b=False)
        old=prev.get(code)
        if old and same_share(row,old):
            if old['d']>row['d']:
                row['d']=old['d']
                row['r']=old['r'][:]
                retained+=1
            elif old['d']==row['d'] and row['d']:
                row['r']=[a if a is not None else b for a,b in zip(row['r'],old['r'])]
            for key in ['x','m','v','b']:row[key]=old[key]
            for key in ('gradeNote','gradeAttempt','ratios','trade'):
                if old.get(key):row[key]=old[key]
            if old.get('diff') and row['d']==old['d']:row['diff']=True
            include_level(row,old.get('grade'),old.get('gradeDay'),old.get('gradeSrc','单只资料'))
            if not idx:row['i']=old['i']
        snapshot=bulk['rows'].get(code) if bulk else None
        if snapshot and row['g'] and row['g']==snapshot['inception']:
            if not row['i']:row['i']=txt(snapshot.get('benchmark'))
            if bulk['sample_date']>row['x'] or (row['b'] and bulk['sample_date']==row['x']):
                age=(date.fromisoformat(bulk['sample_date'])-date.fromisoformat(row['g'])).days
                for key,field in (('m','mdd'),('v','vol')):
                    values=[num(snapshot.get(field+str(y))) if age>=365*y else None for y in (1,3,5)]
                    if row['b'] and row['x']==bulk['sample_date']:
                        values=[a if a is not None else b for a,b in zip(values,row[key])]
                    row[key]=values
                if any(a is not None for a in row['v']+row['m']):
                    row.update(x=bulk['sample_date'],b=True)
                    row.pop('diff',None)
                elif old and same_share(row,old):
                    for key in ('x','m','v','b'):row[key]=old[key]
                else:row.update(x='',b=False)
        e=extras.get(code,{}) if not old or same_share(row,old) else {}
        if e.get('risk'):overlay(row,e['risk'])
        if e.get('info',{}).get('index'):row['i']=e['info']['index']
        if rankday!=row['d']:row.pop('dailyPct',None)
        if ratings:include_level(row,ratings.get(code),date.today().isoformat(),'基金筛选')
    days=Counter(r['d'] for r in records.values() if r['d'])
    main,count=days.most_common(1)[0]
    if count<11000 or (previous and (main<previous['main'] or len(records)<.95*len(prev))):
        raise ValueError('数据缺失或时间倒退，未替换旧版本')
    details={k:v for k,v in extras.items() if k in records and (k not in prev or same_share(records[k],prev[k]))}
    return dict(rows=list(records.values()),details=details,main=main,retained=retained,stamp=datetime.now().strftime('%Y-%m-%d %H:%M'),
                sample=bulk['sample_date'] if bulk else (previous or {}).get('sample',''),market=len(listings),**{k:previous[k] for k in ('indices','peer','seriesCount','ratioChecked','tradeChecked') if previous and k in previous})

def read_page():
    raw=PAGE.read_text(encoding='utf8')
    return json.loads(gzip.decompress(base64.b64decode(raw.split(BEGIN,1)[1].split(END,1)[0])).decode('utf8'))

def replace_text(path,text):
    # 先完整写入同目录临时文件。若同步程序短暂占用目标则重试。
    temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temp.open('w',encoding='utf8',newline='') as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        for attempt in range(4):
            try:
                temp.replace(path)
                break
            except PermissionError:
                if attempt==3:raise
                time.sleep(.4*(attempt+1))
    finally:
        if temp.exists():temp.unlink()

def save_page(template,data):
    encoded=base64.b64encode(gzip.compress(dump(data).encode('utf8'),compresslevel=6)).decode('ascii')
    new=template.split(BEGIN,1)[0]+BEGIN+encoded+END+template.split(END,1)[1]
    if template.count(BEGIN)!=1 or template.count(END)!=1:raise ValueError('页面结构变化，无法替换快照')
    replace_text(PAGE,new)

def refresh(previous,report,*,persist=True,with_bulk=True,publish_core=None):
    import listed, risk_refresh
    report('正在核对沪深交易所名录及天天基金三类排行')
    def load(url):
        for attempt in range(2):
            try:return get(url,100)
            except requests.RequestException:
                if attempt:raise
    with ThreadPoolExecutor(4) as pool:
        market=pool.submit(listed.fetch_listed)
        levels=pool.submit(load,LEVEL_URL)
        tasks={k:pool.submit(load,v) for k,v in URLS.items()}
        texts={k:f.result() for k,f in tasks.items()}
        listings=market.result()
    warning=''
    try:
        report('正在核对天天基金风险等级')
        ratings=levels_from_guide(levels.result())
    except Exception:
        ratings=None
        warning='。风险等级未能更新，保留原记录'
    checked=datetime.now().isoformat(timespec='seconds')
    if publish_core and with_bulk:
        # 先发布名录和收益，较慢的历史风险下载不阻塞这些数据。
        core=assemble(texts,listings,None,previous['details'],previous,ratings)
        core.update(lastFill=previous.get('lastFill',''),marketChecked=checked,guideChecked=checked if ratings else previous.get('guideChecked',''),
                    bulkChecked=previous.get('bulkChecked',''),marketWarning=warning.lstrip('。'))
        publish_core(core)
    bulk=None
    if with_bulk:
        try:
            report('正在核验开放式基金风险快照')
            bulk=risk_refresh.refresh(report)
            if not previous.get('sample','')<=bulk['sample_date']<=date.today().isoformat():raise ValueError('风险参考日不合理')
        except Exception:
            warning+='。批量风险快照未通过本次核验，已保留原记录'
            bulk=None
    report('正在合并并校验数据')
    result=assemble(texts,listings,bulk,previous['details'],previous,ratings)
    result['lastFill']=previous.get('lastFill','')
    result['marketChecked']=checked
    result['guideChecked']=result['marketChecked'] if ratings else previous.get('guideChecked','')
    result['bulkChecked']=datetime.now().isoformat(timespec='seconds') if bulk else previous.get('bulkChecked','')
    result['marketWarning']=warning.lstrip('。')
    if persist:save_page(PAGE.read_text(encoding='utf8'),result)
    return result,warning
