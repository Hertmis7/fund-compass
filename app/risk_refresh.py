"""InvesTool 开放式基金风险快照。仅在调用 refresh 时联网，不会覆盖本地文件。"""
import bisect
import gzip
import html
import json
import re
import time
from datetime import datetime, timedelta
from urllib.request import Request, urlopen


_HOME = 'https://investool.axiaoxin.com/'
_PAGE_SIZE = 2000
_FILTER = (_HOME + 'fund/filter?year_1_rank_ratio=100&this_year_235_rank_ratio=100'
           '&month_6_rank_ratio=100&month_3_rank_ratio=100&min_scale=0&max_scale=20000'
           '&min_estab_years=0&min_manager_years=0&max_135_avg_stddev=100'
           '&min_135_avg_sharp=-100&max_135_avg_retr=100&page_size=' + str(_PAGE_SIZE)
           + '&page_num=')


def _read(url):
    """按页顺序访问，超时后只重试一次。"""
    for attempt in range(2):
        try:
            req = Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept-Encoding': 'gzip'})
            with urlopen(req, timeout=65) as res:
                b = res.read()
                if res.headers.get('Content-Encoding', '').lower() == 'gzip':
                    b = gzip.decompress(b)
                return b.decode('utf-8-sig')
        except (OSError, UnicodeError):
            if attempt:
                raise
            time.sleep(3)


def _clean(cell):
    return html.unescape(' '.join(re.sub('<[^>]*>', ' ', cell).split()))


def _page(text):
    pages = re.search(r'page_num=(\d+)&page_size=[^"]*"><i[^>]*>last_page', text)
    if not pages or '<tbody>' not in text or '</tbody>' not in text:
        raise ValueError('InvesTool 分页或表格格式变化')
    records = {}
    for tr in text.split('<tbody>', 1)[1].split('</tbody>', 1)[0].split('<tr>')[1:]:
        cells = [_clean(s) for s in re.findall('<td[^>]*>(.*?)</td>', tr, re.S)]
        if len(cells) < 22 or not re.fullmatch(r'\d{6}', cells[0][:6]):
            raise ValueError('InvesTool 基金代码或列结构异常')
        code = cells[0][:6]
        # 原表中这一列是跟踪指数名称和代码，并非业绩比较基准。
        row = dict(name=cells[1], type=cells[2], inception=cells[3], benchmark=cells[6])
        for key, cell in zip(('vol', 'mdd', 'sharpe'), cells[9:12]):
            # 原站会把缺失值渲染为零，无法区分真实零值，保守置空。
            pairs = re.findall(r'近([135])年:([-0-9.]+)%', cell)
            if len(pairs) != 3:
                raise ValueError('InvesTool 风险数据列变化')
            for n, value in pairs:
                row[key + n] = float(value) or None
        for key, cell in zip(('week', 'month', 'qtr', 'hy', 'ret1', 'ret2', 'ret3',
                              'ret5', 'ytd', 'all'), cells[12:22]):
            value = re.search(r'收益率:([-0-9.]+)%', cell)
            if value:
                row[key] = float(value.group(1))
        if code in records:
            raise ValueError('InvesTool 本页存在重复代码')
        records[code] = row
    return int(pages[1]), records


def _infer(row, raw):
    """按近周、近年及成立以来三项回报交叉核验样本日，无法唯一匹配时不推断。"""
    series = json.loads(re.search(r'var Data_netWorthTrend\s*=\s*(.*?);', raw)[1])
    dates = [datetime.utcfromtimestamp(d['x'] / 1000 + 8 * 3600).date() for d in series]
    prices = [d['y'] for d in series]
    matches = []
    for d, price in zip(dates[-90:], prices[-90:]):
        if abs((price - 1) * 100 - row['all']) > 0.006:
            continue
        try:
            prev = d.replace(year=d.year - 1)
        except ValueError:
            prev = d.replace(year=d.year - 1, day=28)
        if prev < dates[0]:
            continue
        refs = [(prev, 'ret1'), (d - timedelta(days=7), 'week')]
        if all(abs(100 * (price / prices[bisect.bisect_right(dates, when) - 1] - 1)
                   - row[key]) < .006 for when, key in refs):
            matches.append(d.isoformat())
    return matches[0] if len(matches) == 1 else None


def refresh(progress=None):
    """返回来源更新时间、抽样反推的业绩日和代码字典。指标均以百分点计，回撤为正值。

    source_updated 只表示网页标注的更新时间。sample_date 是抽样推算的业绩日，
    无法确定每只基金的风险指标截止日。外部页面结构异常时抛错，调用方应保留旧快照。
    """
    stamp = re.search(r'更新时间[:：]\s*([0-9-]+ [0-9:]+)', _read(_HOME))
    pages, rows = _page(_read(_FILTER + '1'))
    if not 2 <= pages <= 50 or len(rows) != _PAGE_SIZE:
        raise ValueError('InvesTool 返回的基金数量异常')
    for page in range(2, pages + 1):
        if progress:
            progress(f'读取开放式基金风险数据 {page}/{pages}')
        time.sleep(1)
        count, new = _page(_read(_FILTER + str(page)))
        if (pages != count or not new or rows.keys() & new.keys()
                or (page < pages and len(new) != _PAGE_SIZE)):
            raise ValueError('InvesTool 分页发生变化，本次快照作废')
        rows.update(new)
    samples = {}
    for code in ('005827', '012023', '022340'):
        try:
            raw = _read('https://fund.eastmoney.com/pingzhongdata/' + code + '.js')
            when = _infer(rows[code], raw)
            if when:
                samples[code] = when
        except (OSError, ValueError, TypeError, LookupError, ZeroDivisionError):
            continue
    if len(samples) < 2 or len(set(samples.values())) > 1:
        raise ValueError('抽样核验未能确定风险快照的参考时间，请保留已有数据')
    return dict(source_updated=stamp[1] if stamp else None,
                sample_date=next(iter(samples.values())), rows=rows)
