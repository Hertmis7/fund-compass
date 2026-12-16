"""按自然月区间计算夏普及卡玛。输入日涨跌幅使用百分点，内部按小数运算。"""
from datetime import date,timedelta
from pathlib import Path
import calendar, math, json, gzip, time
import requests
import funddata as fd

STORE=(fd.ROOT/'app'/'daily.gz')
def read_store():
    if not STORE.exists():return {}
    with gzip.open(STORE,'rt',encoding='utf8') as f:
        return {code:(born,series) for code,born,series in map(json.loads,f)}

def save_store(series):
    tmp=STORE.with_suffix('.gz.tmp')
    try:
        with gzip.open(tmp,'wt',encoding='utf8',compresslevel=4,newline='\n') as f:
            for code,(born,v) in series.items():
                f.write(fd.dump([code,born,v[-280:]])+'\n')
        tmp.replace(STORE)
    finally:tmp.unlink(missing_ok=True)

def window(history,months,end,minimum):
    # 起点为相应自然月日期或之前最近一个已披露净值日，起点当日涨跌幅不计入。
    y,m=divmod(end.year*12+end.month-1-months,12)
    m+=1
    cutoff=date(y,m,min(end.day,calendar.monthrange(y,m)[1]))
    key=str(cutoff)
    j=len(history)-1
    while j>=0 and history[j][0]>key:j-=1
    if j<0 or len(history)-1-j<minimum:return None
    start=date.fromisoformat(history[j][0])
    if (cutoff-start).days>12:return None
    prev=start
    wealth=peak=1.
    draw=mean=ss=0.
    for n,(day,value,*_) in enumerate(history[j+1:],1):
        t=date.fromisoformat(day)
        if not 1<=(t-prev).days<=13:return None
        prev=t
        if not isinstance(value,(float,int)) or not math.isfinite(value) or value<=-100:return None
        r=value/100
        delta=r-mean
        mean+=delta/n
        ss+=delta*(r-mean)
        wealth*=1+r
        peak=max(peak,wealth)
        draw=max(draw,1-wealth/peak)
    sharpe=mean*math.sqrt(252*(n-1)/ss) if ss>1e-24 else None
    calmar=math.expm1(math.log(wealth)*365/(end-start).days)/draw if draw>1e-12 else None
    return [round(sharpe,4) if sharpe is not None else None,
            round(calmar,4) if calmar is not None else None,n,str(start),round(draw*100,4)]

def calculate(history):
    n=len(history)
    while n and history[n-1][1] is None:n-=1
    if not n:return None
    if n<len(history):history=history[:n]
    try:
        end=date.fromisoformat(history[-1][0])
        if end>date.today():return None
        values=[window(history,m,end,n) for m,n in [(1,10),(3,40),(12,195)]]
        if any(values):return [str(end),*values]
    except (TypeError,ValueError,IndexError,OverflowError):return None

def eligible(r):
    return r['k']!='REIT' and not r['t'].startswith('货币') and bool(r['d'])

def attach(pack,store):
    coverage=[0]*3
    for r in pack['rows']:
        c=r['c']
        born,v=store.get(c,('',None))
        if born and r['g'] and born!=r['g']:continue
        if not eligible(r):continue
        source=v or pack['details'].get(c,{}).get('hist')
        if source and (not r.get('ratios') or source[-1][0]>=r['ratios'][0]):
            result=calculate(source)
            if result:r['ratios']=result
        if r.get('ratios'):
            for k,period in enumerate(r['ratios'][1:]):
                if period and any(a is not None for a in period[:2]):coverage[k]+=1
    return coverage

def daily(pack,report,limit=350):
    # 相邻交易日复用天天基金当日涨跌幅。跨日缺口及无日涨跌幅的场内排行改用雪球日序列。
    store=read_store()
    rows={r['c']:r for r in pack['rows'] if eligible(r)}
    candidates=[]
    for c,r in rows.items():
        born,hist=store.get(c,('',[]))
        if born and r['g'] and born!=r['g']:
            store.pop(c,None)
            hist=[]
        if hist and hist[-1][0]>=r['d']:continue
        candidates.append((0 if c=='510300' else 1 if hist else 2,hist[-1][0] if hist else '',c))
    candidates.sort()
    session=requests.Session()
    session.headers.update(fd.HEADERS)
    calls=errors=0
    cal={}
    def calendar_map():
        days=[x[0] for x in store.get('510300',('',[]))[1]]
        return dict(zip(days[1:],days))
    cal=calendar_map()
    report('正在按净值日更新夏普、卡玛比率')
    for _,last,c in candidates:
        r=rows[c]
        if last and r.get('dailyPct') is not None and cal.get(r['d'])==last:
            h=store[c][1]
            store[c]=(r['g'],h[-279:]+[[r['d'],r['dailyPct']]])
            continue
        if calls>=limit or errors>=8:continue
        calls+=1
        time.sleep(.2)
        try:
            resp=session.get('https://danjuanfunds.com/djapi/fund/nav/history/'+c+'?size=280&page=1',timeout=(6,12))
            if resp.status_code in (403,429,503):
                errors=8
                continue
            resp.raise_for_status()
            h=fd.history(resp.content.decode('utf8'))
            if h and last<h[-1][0]<=str(date.today()):
                store[c]=(r['g'],h)
                if c=='510300':cal=calendar_map()
            errors=0
        except (requests.RequestException,ValueError,KeyError,TypeError,IndexError):errors+=1
    save_store(store)
    coverage=attach(pack,store)
    report('各期比率已计算 '+str(coverage))
    return coverage

