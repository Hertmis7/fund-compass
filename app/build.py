"""将完整快照拆成按内容命名的静态资源。各列按六位代码升序对齐。"""
import base64, gzip, hashlib, json
from pathlib import Path

root=Path(__file__).resolve().parents[1]
out=root/'dist'
out.mkdir(exist_ok=True)
def dump(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(',',':'),allow_nan=False)
def asset(obj):
    raw=gzip.compress(dump(obj).encode('utf8'),compresslevel=7,mtime=0)
    h=hashlib.sha256(raw).hexdigest()
    (out/(h+'.bin')).write_bytes(raw)
    return [h,len(raw)]

s=(root/'public/index.html').read_text('utf8')
a='<script type="text/plain" id="bundle">'
b='</script><!--FUND-->'
before,blob=s.split(a)
payload,after=blob.split(b)
raw=base64.b64decode(payload)
# 仅供下次云端更新读取，浏览器不会请求这个文件。
(out/'source.gz').write_bytes(raw)
data=json.loads(gzip.decompress(raw))
import shutil
import series
shutil.copyfile(series.TAIL,out/'recent.gz')
rows=sorted(data.pop('rows'),key=lambda r:r['c'])
details=data.pop('details')
assert len({r['c'] for r in rows})==len(rows)
parts={}
groups={'names':'c n p g t k s i l alt src','returns':'d r','risk':'m x b diff','ratios':'ratios','trade':'trade','grades':'grade gradeDay gradeSrc gradeAttempt gradeNote'}
assert set().union(*(r.keys() for r in rows))<=set(' '.join(groups.values()).split())|{'dailyPct','unit','v'}
for key,fields in groups.items():
    cols=fields.split()
    parts[key]=asset([[r.get(k) for r in rows] for k in cols])
# 基金档案与历史走势同组读取。
# 原有长序列与新日收益按日期衔接，图表只在用户查看详情时读取对应分组。
extra={'common':asset({k:data.pop(k,{}) for k in ('indices','peer')})}
recent=series.load(series.TAIL)
shards=[{} for i in range(256)]
for c,d in details.items():
    shards[int(c)%256][c]=d.copy()
bycode={r['c']:r for r in rows}
for i,obj in enumerate(shards):
    for c,h in series.group(i,recent).items():
        if c not in bycode:continue
        h=series.current(bycode[c],h)
        if not h:continue
        d=obj.setdefault(c,{})
        d['daily']=h
        old=d.get('hist',[])
        d['hist']=[v for v in old if v[0]<h[0][0]]
    extra[str(i)]=asset(obj)
    shards[i]=None
m=dict(schema=3,meta=data,parts=parts,extra=extra,columns=groups,count=len(rows))
(out/'version.json').write_text(dump(m),encoding='utf8')
def replace(start,end,repl):
    global after
    i=after.index(start)
    after=after[:i]+repl+after[after.index(end,i):]
replace('async function enrich(', 'async function downloadXlsx(', '')
replace('async function decodePack(', 'function offlineSummary()', '')
replace('async function loadManual()', 'function initSync()', '')
replace('async function boot(){','boot().catch', '')
after=after.split('boot().catch')[0]
after=after.replace("()=>location.reload()","()=>checkLatest(true)")
after=after.replace('符合条件</div>','符合条件的基金代码</div>').replace('份</small></div><small class="counts">','个</small></div><small class="counts">')
after=after.replace('以上为云端','各类份额按代码分别统计，同一基金可能有多个代码。以上为云端')
replace(" $('autotoggle').onchange=", "function exportRows()", " $('update').onclick=()=>checkLatest(true);paintSync(offlineSummary());\n}\n")
after=after.replace('刷新页面','手动同步')
before=before.replace('刷新页面','手动同步').replace('正在读取基金数据…','正在打开基金列表…')
import firstpage
before=before.replace('<div id="screen" hidden>',firstpage.render(rows,after)+'<div id="screen" hidden>')
loader=(root/'app/client.js').read_text('utf8')
html=before+after+'const initial='+dump(m).replace('<','\\u003c')+';\n'+loader+'\n</script></body></html>'
assert 'function asTime' in html and 'function initSync' in html and 'async function downloadXlsx' in html
(out/'index.html').write_text(html,encoding='utf8')
(out/'sw.js').write_text((root/'app/sw.js').read_text('utf8'),encoding='utf8')
print('首页',len(html.encode('utf8')),'列表与筛选',[(k,v[1])for k,v in parts.items()])

