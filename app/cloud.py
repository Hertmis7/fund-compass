"""仅更新公开数据，使用仓库中的网页模板，校验失败时中止发布。"""
from pathlib import Path
import json,gzip,requests
from datetime import date
import funddata as fd,live,grade_fetch as gf
fd.PAGE=fd.ROOT/'public'/'index.html'
template=fd.PAGE.read_text(encoding='utf8')
seed=fd.read_page()
r=requests.get('https://hertmis7.github.io/fund-compass/source.gz',timeout=90,headers={'Cache-Control':'no-cache'})
r.raise_for_status()
data=json.loads(gzip.decompress(r.content) if r.content.startswith(b'\x1f\x8b') else r.content)
if data['main']<seed['main'] or len(data['rows'])<len(seed['rows'])*.95:
    raise ValueError('已发布版本异常')
bulk=data.get('bulkChecked','')[:10]!=str(date.today())
pack,warning=fd.refresh(data,print,persist=False,with_bulk=bulk)
engine=live.Engine(pack,lambda:{})
codes=engine.targets(pack,'auto')[:1200]
if codes:
    rows={row['c']:row for row in pack['rows']}
    reason=gf.run(codes,lambda item:live.apply_grade(rows[item['c']],item))
    if reason:print(reason)
    pack['lastFill']=live.now()
pack['stamp']=live.now()[:16].replace('T',' ')
pack['rev']=live.uuid.uuid4().hex
fd.save_page(template,pack)
assert fd.read_page()==pack
print(live.summarize(pack))
