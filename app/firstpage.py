"""仅嵌入首屏常见代码和基本指标，让慢速网络下也能先看初始列表。"""
import html,re

def render(rows,script):
    codes=re.search(r"const focus='([^']+)'",script)[1].split()[:18]
    bycode={r['c']:r for r in rows}
    def num(x):
        if x is None:return '—'
        return f'<span class="{("up" if x>0 else "down" if x<0 else "")}">{x:+.2f}%</span>'
    items=[]
    for c in codes:
        r=bycode.get(c)
        if not r:continue
        grade=['暂无评级','低风险','中低风险','中风险','中高风险','高风险'][r.get('grade')or 0]
        a,b=(r.get('trade') or ['',''])[:2]
        flags=''
        if a=='暂停申购':flags+='<span class="stateFlag stateBuy">暂停申购</span>'
        if b=='暂停赎回':flags+='<span class="stateFlag stateSell">暂停赎回</span>'
        if a in ('限大额','限大额申购'):flags+='<span class="stateFlag stateLimit">限大额申购</span>'
        items.append(f"""<tr><td class="left"><button class="name" data-wait="{c}">{html.escape(r['n'])}</button><small>{c} · {grade}</small>{flags}</td>
<td class="left"><div class="dir">{html.escape(r['i']or r['t'])}</div></td><td>{num(r['r'][0])}</td><td>{num(r['r'][1])}</td>
<td>{num(r['r'][3])}</td><td>{r['d'] or '—'}</td></tr>""")
    return """<section class="panel" id="initialList" hidden>
<div class="bar"><h2>基金列表</h2><small id="fetchHint" role="status">已载入首屏，正在准备全量筛选与对比…</small></div>
<div id="loadTrack"><span></span></div>
<div class="roll"><table><thead><tr><th>基金名称 / 代码</th><th class="left">投资方向</th><th>近1月</th><th>近3月</th><th>近1年</th><th>净值日</th></tr></thead><tbody>"""+''.join(items)+"""</tbody></table></div></section>
<style>
#initialList{overflow:hidden}
#initialList td:first-child{white-space:normal}
#initialList td:first-child,#initialList th:first-child{width:29%;text-align:left;padding:9px 18px}
#initialList .name,#initialList .dir{white-space:normal;text-align:left;overflow:visible;overflow-wrap:anywhere;text-overflow:clip;max-width:100%;min-width:140px}
#initialList .dir{max-width:300px}
#initialList .bar{flex-wrap:wrap;gap:6px}
#loadTrack{height:3px;background:#e7edf9}
#loadTrack span{display:block;width:5%;height:3px;background:#345bd5;transition:width .24s}
@media(max-width:650px){#initialList td:nth-child(2),#initialList th:nth-child(2),#initialList td:nth-child(6),#initialList th:nth-child(6){display:none}
#initialList th,#initialList td{padding-inline:4px;font-size:12px}
#initialList .name{font-size:12px;min-width:105px}
#initialList td:first-child,#initialList th:first-child{width:38%;padding:8px}
#initialList .bar{display:block;margin-bottom:12px}}
</style>"""

