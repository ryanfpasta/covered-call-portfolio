"""Intraday prices for every catalogue fund, for copies of the app that can't ask Yahoo Finance themselves.

Usage:  python3 live.py OUT.json

Desktop app 1.0.5 and later fetch delayed quotes from Yahoo Finance every minute. Older copies (1.0.4) and
the page opened in a browser can't (Yahoo sends no CORS headers), so they would show the last daily close
while the TradingView chart shows today's trading. .github/workflows/live-prices.yml runs this every few
minutes while the Toronto market is open and publishes OUT.json on the `live-prices` branch; the page reads
it from raw.githubusercontent.com (which allows any origin) and applies it the same way as the app's quotes.

OUT.json: {"at": unix time written, "quoteTime": latest quote time, "fx": USD/CAD,
           "q": {TICKER: [last price, its unix time, previous close, day's open, high, low]}}   (prices in Yahoo's units;
the page puts the few Cboe Canada USD units Yahoo quotes in CAD back in USD, as it does for the app's quotes)
Exits with status 1 and writes nothing if fewer than 80% of funds came back.
"""
import json, os, sys, time, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

here = os.path.dirname(os.path.abspath(__file__))
cat = json.load(open(os.path.join(here, '..', 'data', 'catalog.json'), encoding='utf-8'))
UA = 'Mozilla/5.0 (compatible; covered-call-portfolio intraday prices)'

def yahoo_sym(f):  # same rule as the page: TSX -> .TO, Cboe Canada -> .NE, HBF.U -> HBF-U
    return f.get('yahoo') or f['ticker'].replace('.', '-') + ('.NE' if f.get('exchange') == 'CBOE' else '.TO')

def spark(syms):
    url = ('https://query1.finance.yahoo.com/v8/finance/spark?symbols=' + ','.join(urllib.parse.quote(s) for s in syms)
           + '&range=1d&interval=5m')
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=20) as r:
                return json.load(r)
        except Exception as e:
            err = e; time.sleep(2 + 3 * attempt)
    print(f'  {syms[0]}..: {err}', file=sys.stderr)
    return {}

def last(a): return a[-1] if isinstance(a, list) and a else None

by_sym = {yahoo_sym(f): f['ticker'] for f in cat['funds']}
syms = list(by_sym) + ['USDCAD=X']
batches = [syms[i:i + 20] for i in range(0, len(syms), 20)]
res = {}
with ThreadPoolExecutor(4) as ex:
    for r in ex.map(spark, batches): res.update(r or {})

out, newest = {}, 0
for sym, t in by_sym.items():
    q = res.get(sym) or {}
    # 5-minute bars of the latest session: the last one's close is the price; all of them give the day's
    # open, high and low (for the candlestick chart's latest candle)
    bars = [(b, c) for b, c in zip(q.get('timestamp') or [], q.get('close') or []) if isinstance(b, int) and isinstance(c, (int, float)) and c > 0]
    prev = q.get('chartPreviousClose')
    if bars:
        px, ts = bars[-1][1], bars[-1][0]
        cs = [c for _, c in bars]
        out[t] = [round(px, 4), ts, round(prev, 4) if isinstance(prev, (int, float)) and prev > 0 else None,
                  round(cs[0], 4), round(max(cs), 4), round(min(cs), 4)]
        newest = max(newest, ts)
fxq = res.get('USDCAD=X') or {}
fx = last([c for c in fxq.get('close') or [] if c])

print(f'{len(out)} of {len(by_sym)} funds quoted' + (f', USD/CAD {fx:.4f}' if fx else ''))
if len(out) < 0.8 * len(by_sym):
    print('Too few quotes came back: nothing written.', file=sys.stderr)
    sys.exit(1)
json.dump({'at': int(time.time()), 'quoteTime': newest, 'fx': round(fx, 5) if isinstance(fx, (int, float)) else None, 'q': out},
          open(sys.argv[1], 'w'), separators=(',', ':'))
