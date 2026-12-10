"""Temporary: look for price history for TSX preferreds Yahoo's usual chart lacks. Deleted before merge."""
import json, time, urllib.request, urllib.parse, http.cookiejar, datetime
jar = http.cookiejar.CookieJar(); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
def get(u):
    try:
        with op.open(urllib.request.Request(u, headers={'User-Agent': UA}), timeout=30) as r: return r.status, r.read()
    except urllib.error.HTTPError as e: return e.code, e.read()[:300]
    except Exception as e: return 0, str(e).encode()
out = {}
def chart(sym, q):
    s, b = get(f'https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?{q}')
    try:
        r = json.loads(b)['chart']['result'][0]; ts = r.get('timestamp') or []
        cl = r['indicators']['quote'][0].get('close') or []
        good = [(t, c) for t, c in zip(ts, cl) if c]
        d = lambda t: datetime.datetime.utcfromtimestamp(t).date().isoformat()
        return {'status': s, 'bars': len(ts), 'withClose': len(good), 'first': d(good[0][0]) if good else None,
                'last': d(good[-1][0]) if good else None, 'firstTrade': r['meta'].get('firstTradeDate') and d(r['meta']['firstTradeDate']),
                'exch': r['meta'].get('exchangeName'), 'px': r['meta'].get('regularMarketPrice'), 'sample': good[:3]}
    except Exception as e: return {'status': s, 'err': b[:200].decode('utf-8', 'replace')}
now = int(time.time())
for base in ['FTN', 'BPYP', 'TRP', 'BNPR', 'BCE']:
    ser = 'C' if base == 'BNPR' else 'A'
    for sym in [f'{base}-P{ser}.TO', f'{base}-P{ser}.NE', f'{base}-PR-{ser}.TO', f'{base}-PR{ser}.TO', f'{base}.PR.{ser}.TO', f'{base}-P-{ser}.TO']:
        for q in ['range=max&interval=1d', f'period1=1420070400&period2={now}&interval=1d', 'range=5y&interval=1wk', 'range=10y&interval=1mo']:
            out[f'{sym} {q[:18]}'] = chart(sym, q); time.sleep(0.4)
for u in ['https://stooq.com/q/d/l/?s=ftn-pa.to&i=d', 'https://stooq.com/q/d/l/?s=ftn.pr.a&i=d', 'https://stooq.com/q/d/l/?s=bce-pa.ca&i=d']:
    s, b = get(u); out[u] = {'status': s, 'head': b[:200].decode('utf-8', 'replace')}
s, b = get('https://query2.finance.yahoo.com/v1/finance/search?q=FTN.PR.A&quotesCount=10&newsCount=0')
out['search FTN.PR.A'] = {'status': s, 'body': b[:1500].decode('utf-8', 'replace')}
s, b = get('https://query2.finance.yahoo.com/v1/finance/search?q=Financial%2015%20Split&quotesCount=10&newsCount=0')
out['search name'] = {'status': s, 'body': b[:1500].decode('utf-8', 'replace')}
json.dump(out, open('dev/probe-out.json', 'w'), indent=1)
