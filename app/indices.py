"""下载可切换的市场价格指数。指数只作为对照，不替代基金合同里的复合基准。"""
from concurrent.futures import ThreadPoolExecutor
import json,requests,time
from datetime import date
import funddata as f

NAMES={'sh000300':'沪深300','sh000905':'中证500','sh000852':'中证1000','sh000016':'上证50',
       'sh000001':'上证指数','sz399001':'深证成指','sz399006':'创业板指','sh000688':'科创50',
       'sh000932':'中证消费','sh000922':'中证红利','sh000012':'上证国债','sh000985':'中证全指'}
def get(code):
    for attempt in range(3):
        try:
            d=json.loads(f.get('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param='+code+',day,,,830,qfq',20))['data'][code]
            series=[[x[0],float(x[2])] for x in d.get('day',d.get('qfqday',[]))]
            if len(series)>180 and all(f.valid_day(v[0]) and 0<v[1]<1e7 and (i==0 or series[i-1][0]<v[0])for i,v in enumerate(series)) and series[-1][0]<=str(date.today()):return series
        except (requests.RequestException,ValueError,KeyError,TypeError,IndexError):pass
        time.sleep(attempt+1)
    return []

def update(previous):
    result=previous.copy()
    with ThreadPoolExecutor(3) as pool:
        for c,v in zip(NAMES,pool.map(get,NAMES)):
            if v and (not previous.get(NAMES[c])or v[-1][0]>=previous[NAMES[c]][-1][0]):result[NAMES[c]]=v
    return result
if __name__=='__main__':
    data=update({})
    print([(k,len(v),v[-1])for k,v in data.items()])
    if data:f.replace_text(f.ROOT/'app'/'indices.json',f.dump(data))
