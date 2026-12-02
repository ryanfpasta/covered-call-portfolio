"""Refresh prices, 52-week ranges and the USD/CAD rate in ../data/catalog.json from Yahoo Finance.

Usage:  python3 prices.py      (then run build.py)
Run each evening by .github/workflows/refresh-data.yml. Distributions, MERs and the rest still come
from coveredcalldirectory.com (convert.py), which doesn't allow downloads from GitHub's servers.
A fund's distribution yield is rescaled to the new price (latest distribution x payments per year
over price, as the directory computes it). Nothing is written if fewer than 80% of prices came back.
"""
import datetime, json, os, sys, time, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

here = os.path.dirname(os.path.abspath(__file__))
path = os.path.join(here, '..', 'data', 'catalog.json')
cat = json.load(open(path, encoding='utf-8'))
UA = 'Mozilla/5.0 (compatible; covered-call-portfolio daily price refresh)'

def chart(sym):
    url = 'https://query1.finance.yahoo.com/v8/finance/chart/' + urllib.parse.quote(sym) + '?range=1y&interval=1d'
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=20) as r:
                res = json.load(r)['chart']['result'][0]
            return res
        except Exception as e:
            err = e; time.sleep(2 + 4 * attempt)
    print(f'  {sym}: {err}', file=sys.stderr)
    return None

def yahoo_sym(f):  # same rule as the page: TSX -> .TO, Cboe Canada -> .NE, HBF.U -> HBF-U
    return f['ticker'].replace('.', '-') + ('.NE' if f.get('exchange') == 'CBOE' else '.TO')

def quote(f):
    res = chart(yahoo_sym(f))
    if not res: return f['ticker'], None
    m = res.get('meta', {})
    px = m.get('regularMarketPrice')
    q = (res.get('indicators', {}).get('quote') or [{}])[0]
    closes = [c for c in (q.get('close') or []) if c]
    highs = [h for h in (q.get('high') or []) if h]; lows = [l for l in (q.get('low') or []) if l]
    if not px or px <= 0: return f['ticker'], None
    return f['ticker'], dict(price=round(px, 4),
        prevClose=round(closes[-2], 4) if len(closes) >= 2 else m.get('chartPreviousClose'),
        wkHigh=round(max(highs + [px]), 4) if highs else m.get('fiftyTwoWeekHigh'),
        wkLow=round(min(lows + [px]), 4) if lows else m.get('fiftyTwoWeekLow'),
        time=m.get('regularMarketTime'))

funds = cat['funds']
with ThreadPoolExecutor(max_workers=4) as ex:
    got = dict(ex.map(quote, funds))
ok = {t: v for t, v in got.items() if v}
print(f'{len(ok)} of {len(funds)} prices received')
if len(ok) < 0.8 * len(funds):
    sys.exit('too few prices came back: catalog left unchanged')

latest = 0
for f in funds:
    v = ok.get(f['ticker'])
    if not v: continue
    old = f.get('price')
    if old and f.get('distributionYield') is not None:
        f['distributionYield'] = round(f['distributionYield'] * old / v['price'], 2)
    for k in ('price', 'prevClose', 'wkHigh', 'wkLow'):
        if v.get(k) is not None: f[k] = v[k]
    latest = max(latest, v.get('time') or 0)

fx = chart('USDCAD=X')
if fx and fx.get('meta', {}).get('regularMarketPrice'):
    cat['fx'] = {'usdCad': round(fx['meta']['regularMarketPrice'], 4),
                 'asOf': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'source': 'yahoo'}
when = datetime.datetime.fromtimestamp(latest, datetime.timezone.utc) if latest else datetime.datetime.now(datetime.timezone.utc)
cat['updated'] = when.strftime('%Y-%m-%dT%H:%M:%S.000Z')
cat['asOf'] = when.astimezone(ZoneInfo('America/Toronto')).date().isoformat()
cat['pricesSource'] = 'Yahoo Finance'
json.dump(cat, open(path, 'w', encoding='utf-8'), separators=(',', ':'), ensure_ascii=False)
print(f"prices as of {cat['updated']} ({cat['asOf']}), USD/CAD {cat['fx'].get('usdCad')}")
