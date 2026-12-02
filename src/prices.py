"""Refresh prices, 52-week ranges and the USD/CAD rate in ../data/catalog.json from Yahoo Finance.

Usage:  python3 prices.py      (then run build.py)
Run after each trading day's close (about 4:25 PM Toronto, with later retries) by .github/workflows/refresh-data.yml. Distributions, MERs and the rest still come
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

TZ = ZoneInfo('America/Toronto')
def day(ts): return datetime.datetime.fromtimestamp(ts, TZ).date().isoformat()

def quote(f):
    """Last trade, previous close, 52-week range and last-trade date for one fund.
    price = Yahoo's last trade (regularMarketPrice), which after 4 PM ET is the day's close.
    prevClose = the close of the session before the latest one; if the fund didn't trade in the latest
    session it is the price itself (no change that day), not the close from two sessions back."""
    res = chart(yahoo_sym(f))
    if not res: return f['ticker'], None
    m = res.get('meta', {})
    px = m.get('regularMarketPrice')
    if not px or px <= 0: return f['ticker'], None
    q = (res.get('indicators', {}).get('quote') or [{}])[0]
    ts = res.get('timestamp') or []
    bars = [(t, c, h, l) for t, c, h, l in zip(ts, q.get('close') or [], q.get('high') or [], q.get('low') or [])]
    # Cboe Canada USD units (e.g. BCCC-U.NE): Yahoo gives the last trade in USD but the daily bars in CAD.
    # Spot that (bars ~ price x USD/CAD) and put the bars back in USD.
    scale = 1.0
    closes = [c for _, c, _, _ in bars if c]
    if f.get('currency') == 'USD' and closes and FX and abs(closes[-1] / px / FX - 1) < 0.04 and abs(closes[-1] / px - 1) > 0.15:
        scale = 1 / FX
    bars = [(t, c and c * scale, h and h * scale, l and l * scale) for t, c, h, l in bars]
    traded_last = bool(bars) and bool(bars[-1][1])
    earlier = [c for _, c, _, _ in bars[:-1] if c]
    prev = (earlier[-1] if earlier else None) if traded_last else px
    highs = [h for _, _, h, _ in bars if h]; lows = [l for _, _, _, l in bars if l]
    when = m.get('regularMarketTime')
    return f['ticker'], dict(price=round(px, 4),
        prevClose=round(prev, 4) if prev else m.get('chartPreviousClose'),
        wkHigh=round(max(highs + [px]), 4) if highs else m.get('fiftyTwoWeekHigh'),
        wkLow=round(min(lows + [px]), 4) if lows else m.get('fiftyTwoWeekLow'),
        priceDate=day(when) if when else None,
        time=when, session=ts[-1] if ts else None)

fx = chart('USDCAD=X')
FX = fx.get('meta', {}).get('regularMarketPrice') if fx else None

funds = cat['funds']
with ThreadPoolExecutor(max_workers=4) as ex:
    got = dict(ex.map(quote, funds))
ok = {t: v for t, v in got.items() if v}
print(f'{len(ok)} of {len(funds)} prices received')
if len(ok) < 0.8 * len(funds):
    sys.exit('too few prices came back: catalog left unchanged')

latest = session = 0
for f in funds:
    v = ok.get(f['ticker'])
    if not v: continue
    old = f.get('price')
    if old and f.get('currency') == 'USD' and FX and abs(old / v['price'] / FX - 1) < 0.04:
        old = old / FX   # the directory lists some USD units (Cboe Canada .U) at a CAD price
    if old and f.get('distributionYield') is not None:
        f['distributionYield'] = round(f['distributionYield'] * old / v['price'], 2)
    for k in ('price', 'prevClose', 'wkHigh', 'wkLow', 'priceDate'):
        if v.get(k) is not None: f[k] = v[k]
    latest = max(latest, v.get('time') or 0)
    session = max(session, v.get('session') or 0)

if FX:
    cat['fx'] = {'usdCad': round(FX, 4),
                 'asOf': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'source': 'yahoo'}
when = datetime.datetime.fromtimestamp(latest, datetime.timezone.utc) if latest else datetime.datetime.now(datetime.timezone.utc)
cat['updated'] = when.strftime('%Y-%m-%dT%H:%M:%S.000Z')
# the trading day the prices are for: the latest session Yahoo has bars for (not the run date)
cat['asOf'] = day(session) if session else when.astimezone(TZ).date().isoformat()
cat['pricesSource'] = 'Yahoo Finance'
json.dump(cat, open(path, 'w', encoding='utf-8'), separators=(',', ':'), ensure_ascii=False)
print(f"prices as of {cat['updated']} ({cat['asOf']}), USD/CAD {cat['fx'].get('usdCad')}")
