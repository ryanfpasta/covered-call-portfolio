"""Convert coveredcalldirectory.com's public catalogue feed into ../data/catalog.json.

Usage:  python3 convert.py raw.json
raw.json is https://coveredcalldirectory.com/api/data-CA.json?light=1 saved as-is
(an older column-packed export with "cols" is also accepted).
Then run build.py to rebuild index.html and version.json.
"""
import datetime, json, os, re, sys
from zoneinfo import ZoneInfo

here = os.path.dirname(os.path.abspath(__file__))
d = json.load(open(sys.argv[1] if len(sys.argv) > 1 else 'catalog-raw.json', encoding='utf-8'))

def rng(s):
    n = [float(x) for x in re.findall(r'\d+(?:\.\d+)?', s or '')]
    return round(sum(n)/len(n), 1) if n else None
def money(s):
    if not s: return None
    if s == 'At-The-Money': return 0.0
    if 'OTM' in s or 'ATM' in s: return rng(s)
    return None
def lev(on, s):
    if not on: return 0
    n = re.findall(r'\d+', s or ''); return float(n[0]) if n else None

def rows():
    if 'cols' in d:   # old column-packed export
        for r in d['funds']:
            f = dict(zip(d['cols'], r))
            f['sectors'] = [s for s in (f.get('sectors') or '').split('|') if s]
            f['aum'] = f.get('aumM')
            f['dists'] = [dict(exDate=a, payDate=b, amount=c, projected=bool(p)) for a, b, c, p in f['dist']]
            yield f
    else:             # public light feed
        for f in d['funds']:
            f = dict(f)
            f['dists'] = [dict(exDate=x.get('date'), payDate=x.get('payDate') or x.get('date'), amount=x.get('amount'),
                               projected=bool(x.get('projected') or x.get('estimated')),
                               **({'special': True} if x.get('special') else {}))
                          for x in f.get('distHistory') or [] if x.get('amount') is not None]
            yield f

# USD units whose distributions are declared in CAD (Global X's Cboe Canada .U units pay the CAD units' amount,
# per Global X's distribution announcements). The directory lists their price in CAD too; prices.py replaces
# it with the USD trading price, and the page converts these distributions to USD.
DIST_IN_CAD = {'BCCC.U', 'BCCL.U', 'RSCC.U'}

out = []
for f in rows():
    t = f['ticker']
    cur = 'USD' if f.get('tradedIn') == '$USD' or t.endswith('.U') else 'CAD'
    cw = f.get('callWritePct')
    out.append(dict(ticker=t, name=f['name'], provider=f['provider'], exchange=f['exchange'],
      category=f['sectors'][0] if f['sectors'] else '', sectors=f['sectors'],
      strategy=f.get('strategyType'), currency=cur, currencyHedging=f.get('currencyHedging'),
      price=f.get('price'), prevClose=f.get('prevClose'), wkHigh=f.get('wkHigh'), wkLow=f.get('wkLow'),
      distributionYield=f.get('yield'), mer=f.get('mer'),
      aum=round(f['aum']*1e6) if f.get('aum') is not None else None, aumCurrency=f.get('aumCurrency') or 'CAD',
      coverage=rng(cw) if cw not in (None, 'Flexible', 'Aggressive') else None, coverageText=cw or '',
      moneyness=f.get('callStyle') or '', moneynessOtmPct=money(f.get('callStyle')),
      leverage=lev(f.get('leverage'), f.get('leveragePct')), leverageText=(f.get('leveragePct') if f.get('leverage') else 'None'),
      frequency=f.get('distFreq'), latestDist=f.get('latestDist'), distStreak=f.get('distStreak'), inception=f.get('inception'),
      holdingsCount=f.get('holdings'), website=f.get('website'), shares=None,
      url='https://coveredcalldirectory.com/ca/etf/'+t.lower().replace('.', '-'),
      distributions=sorted(f['dists'], key=lambda x: x['exDate'] or '', reverse=True),
      **({'distCurrency': 'CAD'} if t in DIST_IN_CAD else {})))

updated = d['updated']
# the market date the prices belong to, in Toronto time (an evening UTC update is still that day in Canada)
when = datetime.datetime.fromisoformat(updated.replace('Z', '+00:00')).astimezone(ZoneInfo('America/Toronto'))
fx = d.get('fx') if isinstance(d.get('fx'), dict) and d['fx'].get('usdCad') else None
if not fx:  # the feed had no USD/CAD rate: keep the one already in the catalog
    try: fx = json.load(open(os.path.join(here, '..', 'data', 'catalog.json'), encoding='utf-8'))['fx']
    except Exception: fx = {'usdCad': 1.0, 'source': 'none'}
assert len(out) >= 300, f'only {len(out)} funds in the feed: not replacing the catalog'
# funds the directory doesn't list (data/extra-funds.json): keep the copy already in the catalog, which
# prices.py and extra_funds.py keep current, or start from the hand-made seed
try: prev = {f['ticker']: f for f in json.load(open(os.path.join(here, '..', 'data', 'catalog.json'), encoding='utf-8'))['funds'] if f.get('manual')}
except Exception: prev = {}
have = {f['ticker'] for f in out}
for x in json.load(open(os.path.join(here, '..', 'data', 'extra-funds.json'), encoding='utf-8'))['funds']:
    t = x['fund']['ticker']
    if t not in have: out.append(prev.get(t) or x['fund'])
res = dict(asOf=when.date().isoformat(), updated=updated, fx=fx, source='coveredcalldirectory.com', funds=out)
path = os.path.join(here, '..', 'data', 'catalog.json')
json.dump(res, open(path, 'w', encoding='utf-8'), separators=(',', ':'), ensure_ascii=False)
print(f"{len(out)} funds, as of {res['asOf']} (updated {updated}), USD/CAD {fx.get('usdCad')}, {sum(1 for x in out if x['currency']=='USD')} USD funds")
