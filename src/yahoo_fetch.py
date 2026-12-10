"""Fetch raw Yahoo Finance data for every covered call fund in data/catalog.json (dev helper for funds.py).

Usage:  python3 yahoo_fetch.py out.json
Per fund: v7 quote (with crumb), v10 quoteSummary (fundProfile, defaultKeyStatistics, summaryDetail,
calendarEvents, assetProfile, topHoldings) and v8 chart (3 years, daily, with dividend events).
"""
import http.cookiejar, json, os, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

here = os.path.dirname(os.path.abspath(__file__))
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

def get(url, tries=3):
    err = None
    for a in range(tries):
        try:
            with opener.open(urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': '*/*'}), timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            err = e
            if e.code == 404: break
            time.sleep(3 + 6 * a if e.code == 429 else 1 + 2 * a)
        except Exception as e:
            err = e; time.sleep(1 + 2 * a)
    raise err

def ysym(f): return f['ticker'].replace('.', '-') + ('.NE' if f.get('exchange') == 'CBOE' else '.TO')

cat = json.load(open(os.path.join(here, '..', 'data', 'catalog.json'), encoding='utf-8'))['funds']
try: get('https://fc.yahoo.com/', tries=1)
except Exception: pass
crumb = get('https://query2.finance.yahoo.com/v1/test/getcrumb').decode().strip()
print('crumb ok' if crumb and len(crumb) < 40 else 'no crumb')

syms = [ysym(f) for f in cat]
quotes = {}
for i in range(0, len(syms), 100):
    u = 'https://query2.finance.yahoo.com/v7/finance/quote?symbols=' + urllib.parse.quote(','.join(syms[i:i+100])) + '&crumb=' + urllib.parse.quote(crumb)
    try:
        for q in json.loads(get(u))['quoteResponse']['result']: quotes[q['symbol']] = q
    except Exception as e: print('quote batch failed', e)

MODS = 'fundProfile,defaultKeyStatistics,summaryDetail,calendarEvents,assetProfile,topHoldings,quoteType,price'
def one(f):
    s = ysym(f); out = {'ticker': f['ticker'], 'y': s, 'quote': quotes.get(s)}
    try: out['summary'] = json.loads(get(f'https://query2.finance.yahoo.com/v10/finance/quoteSummary/{urllib.parse.quote(s)}?modules={MODS}&crumb={urllib.parse.quote(crumb)}'))['quoteSummary']['result'][0]
    except Exception as e: out['summaryErr'] = str(e)
    try:
        r = json.loads(get(f'https://query2.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(s)}?range=3y&interval=1d&events=div%7Csplit'))['chart']['result'][0]
        q = (r.get('indicators', {}).get('quote') or [{}])[0]
        out['chart'] = {'meta': r.get('meta'), 'events': r.get('events'), 'ts': r.get('timestamp'), 'close': q.get('close')}
    except Exception as e: out['chartErr'] = str(e)
    return out

with ThreadPoolExecutor(max_workers=4) as ex: res = list(ex.map(one, cat))
json.dump({'fetched': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'funds': res}, open(sys.argv[1], 'w'), separators=(',', ':'))
print(len(quotes), 'quotes;', sum(1 for r in res if 'summary' in r), 'summaries;', sum(1 for r in res if 'chart' in r), 'charts of', len(res))
