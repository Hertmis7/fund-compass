"""日序列存放在本地数据目录。按代码分片，增量日期单独保存。"""
from collections import defaultdict
from datetime import date,timedelta
from pathlib import Path
import gzip,json,time,math,requests,concurrent.futures as cf
import funddata as fd,ratios,indices

DATA=fd.ROOT/'app'
SEED=DATA/'seed'
TAIL=DATA/'recent.gz'
def load(p,default=None):
    if not p.exists():return {} if default is None else default
    with gzip.open(p,'rt',encoding='utf8')as f:return json.load(f)
def save(p,data):
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix('.tmp')
    with gzip.open(tmp,'wt',encoding='utf8',compresslevel=5)as f:f.write(fd.dump(data))
    tmp.replace(p)

def number(c):return int(c)%256
def shard(i):return SEED/('%03d.gz'%i)
def merge(old,new):
    if not new:return old
    if not old:return new
    if old[-1][0]>new[-1][0]:return old
    return ([v for v in old if v[0]<new[0][0]]+new)[-850:]
def group(i,recent):
    base=load(shard(i))
    for c,v in recent.get(str(i),{}).items():
        base[c]=merge(base.get(c),v)
    return base
def current(r,h):
    # 转型或份额变更前的日序列不计入当前基金。只按同日同净值的排行补充空值。
    if h and r.get('g') and h[0][0]<r['g']:h=[v for v in h if v[0]>=r['g']]
    if h and h[-1][1] is None and h[-1][0]==r['d'] and len(h[-1])>=3 and r.get('unit') and r['unit']==h[-1][2] and r.get('dailyPct') is not None:
        h=h[:-1]+[[r['d'],r['dailyPct'],r['unit']]]
    return h
def single(c):
    i=number(c)
    return group(i,load(TAIL)).get(c,[])
def unique_days(values):
    # 来源可能重复返回同日净值。仅合并完全一致的记录，冲突时只保留后续连续段。
    seen={}
    conflict=''
    for rec in values:
        d=rec[0]
        if d in seen and seen[d]!=rec:conflict=max(conflict,d)
        seen[d]=rec
    return [rec for d,rec in seen.items() if d>conflict]
def hist(raw,cash=False):
    out=json.loads(raw)
    if out.get('result_code')!=0:return []
    v=[[x['date'],fd.num(x.get('percentage')),fd.num(x.get('nav'))] for x in reversed(out['data']['items'])]
    v=unique_days(v)
    if not v or any(not fd.valid_day(x[0]) or i and x[0]<=v[i-1][0] for i,x in enumerate(v)):return []
    return v
def fetch(code,n=820):
    return hist(fd.get('https://danjuanfunds.com/djapi/fund/nav/history/'+code+'?size='+str(n)+'&page=1',15))
def add_profiles(pack,profiles):
    for r in pack['rows']:
        c=r['c']
        if c not in profiles:continue
        bench,index,org,indexcode,birth=profiles[c][:5]
        if birth and r.get('g') and r['g']!=birth:continue
        if index and not r.get('i'):r['i']=index
        if bench or index or org:
            info=pack['details'].setdefault(c,{}).setdefault('info',{})
            for k,v in [('bench',bench),('index',index),('org',org)]:
                if v and not info.get(k):info[k]=v

def aggregates(pack,report=print,online=False,limit=0):
    # 以每个交易日有有效收益的同一细分类型代码等权计算，含本基金，未披露时不补零。
    bycode={r['c']:r for r in pack['rows']}
    recent=load(TAIL)
    pending=[]
    if online:
        report('正在核对交易日、市场指数和缺少的净值')
        pack['indices']=indices.update(pack.get('indices',{}))
        bench=pack['indices'].get('沪深300',[])
        prev={a[0]:b[0] for a,b in zip(bench[1:],bench)}
        for i in range(256):
            chunk=group(i,recent)
            for c,h in chunk.items():
                r=bycode.get(c)
                if not h or not r or not r['d'] or h[-1][0]>=r['d']:continue
                d=r['d']
                if r.get('dailyPct')is not None and r.get('unit') and prev.get(d)==h[-1][0]:
                    a=recent.setdefault(str(i),{}).setdefault(c,[])
                    a.append([d,r['dailyPct'],r['unit']])
                else:pending.append((h[-1][0],c))
        ids=sorted(pending)+[('',r['c'])for r in pack['rows'] if r.get('d') and not r.get('ratios') and ratios.eligible(r) and r.get('g') and (date.today()-date.fromisoformat(r['g'])).days>30]
        targets=list(dict.fromkeys(c for _,c in ids))[:limit]
        import batch
        def query(c):
            r=bycode[c]
            size=40 if r.get('ratios') and (date.today()-date.fromisoformat(r['ratios'][0])).days<30 else 820
            return fetch(c,size)
        for c,h in batch.collect(targets,query,report,'补查日净值'):
            if h and h[-1][0]<=str(date.today()):
                subset=recent.setdefault(str(number(c)),{})
                subset[c]=merge(subset.get(c),h)
        save(TAIL,recent)
    report('正在计算同类平均与风险调整后收益')
    peer=defaultdict(lambda:defaultdict(lambda:[0.,0]))
    counts=[0,0,0]
    seen=0
    for i in range(256):
        for c,h in group(i,recent).items():
            r=bycode.get(c)
            if not r or not h or h[-1][0]>str(date.today()):continue
            h=current(r,h)
            if not h:continue
            if r.get('ratios') and any(w and w[3]<r.get('g','') for w in r['ratios'][1:]):r.pop('ratios')
            seen+=1
            cash=r['t'].startswith('货币')
            if not cash and not ratios.eligible(r):continue
            values=None if cash else ratios.calculate(h)
            if values and (not r.get('ratios') or values[0]>=r['ratios'][0]):r['ratios']=values
            for k,w in enumerate((r.get('ratios') or [])[1:]):
                if w and w[0]!=None:counts[k]+=1
            bucket=peer[r['t']]
            for rec in h:
                d,v=rec[:2]
                if cash:v=rec[2]/100 if len(rec)>2 and rec[2]!=None else None
                if v is None or v<=-100:continue
                a=bucket[d];a[0]+=v;a[1]+=1
    pack['peer']={k:[[d,round(s/n,6),n] for d,(s,n)in sorted(vals.items()) if n>=2]for k,vals in peer.items()}
    pack['seriesCount']=seen
    report('有效日序列 '+str(seen)+'，夏普样本 '+str(counts))

