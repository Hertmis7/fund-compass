"""天天基金场外申赎状态。区分限大额、封闭期、场内交易和暂停。"""
from datetime import datetime,date
import json,re,time,requests
import funddata as fd
URL='https://fund.eastmoney.com/Data/Fund_JJJZ_Data.aspx?t=8&page=1%2C50000&js=reData&sort=fcode%2Casc'
def parse(raw):
    body=json.JSONDecoder().raw_decode(raw[raw.index('['):])[0]
    counter=re.search(r'record:\s*"?(\d+)',raw)
    if not counter or len(body)!=int(counter[1]) or len(body)<20000:raise ValueError('申赎表记录不全')
    result={}
    for r in body:
        if len(r)!=13 or not re.fullmatch('[0-9]{6}',r[0]) or r[0]in result:raise ValueError('申赎字段变化')
        if any(len(v)>15 for v in r[5:7]):raise ValueError('申赎状态异常')
        if r[5]or r[6]:result[r[0]]=(r[1],fd.txt(r[5]),fd.txt(r[6]),fd.valid_day(r[7]))
    if len(result)<20000:raise ValueError('缺少有效申赎状态')
    return result

def fetch():
    for tries in range(3):
        try:return parse(fd.get(URL,90))
        except requests.RequestException:
            if tries==2:raise
            time.sleep(2)
def apply(pack,states,when,profiles=None):
    left=[]
    for r in pack['rows']:
        c=r['c']
        val=states.get(c)
        if val and val[0]in (r['n'],r.get('alt')):
            r['trade']=[val[1],val[2],val[3],when,'申赎表']
        elif profiles and c in profiles and len(profiles[c])>=7 and any(profiles[c][5:7]):
            profile=profiles[c]
            if not r['g'] or not profile[4] or profile[4]==r['g']:
                r['trade']=[profile[5],profile[6],'',when,'单只资料']
        elif not r.get('trade') or r['trade'][3]!=when:left.append(c)
    pack['tradeChecked']=when
    return left
def update(pack,report):
    report('正在核对场外申购与赎回状态')
    try:
        states=fetch()
    except (requests.RequestException,ValueError,TypeError,KeyError,IndexError):
        pack['marketWarning']=(pack.get('marketWarning','')+' 申赎表核对失败，请留意原采集时间。').strip()
        return
    stamp=datetime.now().isoformat(timespec='minutes')
    rows={r['c']:r for r in pack['rows']}
    left=apply(pack,states,stamp)
    s=requests.Session()
    s.headers.update(fd.HEADERS)
    errors=0
    for i,c in enumerate(left[:850]):
        row=rows[c]
        if row.get('trade') and row['trade'][3][:10]==stamp[:10]:continue
        if i%100==0:report('核对申赎表未覆盖的代码 '+str(i)+' / '+str(len(left)))
        try:
            time.sleep(.2)
            res=s.get('https://j5.dfcfw.com/sc/tfs/qt/v2.0.1/'+c+'.json',timeout=(5,10))
            if res.status_code in (403,429,503):break
            res.raise_for_status()
            j=res.json()['JJXQ']['Datas']
            if j['FCODE']!=c or j['SHORTNAME']!=row['n']:continue
            a,b=fd.txt(j.get('SGZT')),fd.txt(j.get('SHZT'))
            if a or b:row['trade']=[a,b,'',datetime.now().isoformat(timespec='minutes'),'单只资料']
            errors=0
        except (KeyError,TypeError,requests.RequestException,ValueError):
            errors+=1
            if errors>=6:break

