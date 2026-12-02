"""Keep the funds that coveredcalldirectory.com doesn't list (data/extra-funds.json, e.g. Canadian Banc Corp. BK)
up to date in ../data/catalog.json: add each new distribution from Yahoo Finance and roll the estimates forward.

Usage:  python3 extra_funds.py      (after prices.py, before build.py)
Run each evening by .github/workflows/refresh-data.yml. Prices come from prices.py like every other fund.
- a dividend Yahoo lists after the latest one in the catalog is added as paid on the 10th of the next month
  (the business day before when the 10th is a weekend), Quadravest's usual pay date; ex-date = record date
- a share split Yahoo lists after a stored payment scales the earlier payments to the new share count
- the estimates are the next three month-ends at the latest amount; the latest 13 actual payments are kept
Nothing is changed for a fund when Yahoo can't be reached.
"""
import datetime, json, os, sys, time, urllib.parse, urllib.request
from zoneinfo import ZoneInfo

here = os.path.dirname(os.path.abspath(__file__))
path = os.path.join(here, '..', 'data', 'catalog.json')
cat = json.load(open(path, encoding='utf-8'))
TZ = ZoneInfo('America/Toronto')
UA = 'Mozilla/5.0 (compatible; covered-call-portfolio daily refresh)'

def chart(sym):
    url = ('https://query1.finance.yahoo.com/v8/finance/chart/' + urllib.parse.quote(sym)
           + '?range=6mo&interval=1d&events=div%7Csplit')
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=20) as r:
                return json.load(r)['chart']['result'][0]
        except Exception as e:
            err = e; time.sleep(2 + 4 * attempt)
    print(f'  {sym}: {err}', file=sys.stderr)
    return None

def day(ts): return datetime.datetime.fromtimestamp(ts, TZ).date()

def pay_date(rec):  # the 10th of the next month, or the business day before
    y, m = (rec.year + 1, 1) if rec.month == 12 else (rec.year, rec.month + 1)
    d = datetime.date(y, m, 10)
    while d.weekday() >= 5: d -= datetime.timedelta(days=1)
    return d

def month_end(y, m):  # last weekday of the month
    d = datetime.date(y + (m == 12), m % 12 + 1, 1) - datetime.timedelta(days=1)
    while d.weekday() >= 5: d -= datetime.timedelta(days=1)
    return d

changed = 0
for f in cat['funds']:
    if not f.get('manual'): continue
    res = chart(f['ticker'].replace('.', '-') + ('.NE' if f.get('exchange') == 'CBOE' else '.TO'))
    if not res: continue
    ev = res.get('events') or {}
    actual = [d for d in f.get('distributions') or [] if not d.get('projected')]
    last = max((d['exDate'] for d in actual), default='')
    # share splits after a stored payment: scale the earlier payments to today's share count
    for s in sorted((ev.get('splits') or {}).values(), key=lambda s: s['date']):
        when, ratio = day(s['date']).isoformat(), s['numerator'] / s['denominator']
        if ratio > 0 and ratio != 1 and any(d['exDate'] < when for d in actual) and when > last:
            for d in actual:
                if d['exDate'] < when:
                    d.setdefault('asPaid', d['amount']); d['amount'] = round(d['amount'] / ratio, 5)
            print(f"{f['ticker']}: {s['numerator']}-for-{s['denominator']} split on {when}")
    for v in sorted((ev.get('dividends') or {}).values(), key=lambda v: v['date']):
        ex = day(v['date'])
        if ex.isoformat() <= last or not v.get('amount'): continue
        actual.append(dict(exDate=ex.isoformat(), payDate=pay_date(ex).isoformat(), amount=round(v['amount'], 5),
                           projected=False, source='Yahoo Finance'))
        last = ex.isoformat()
        print(f"{f['ticker']}: new distribution {v['amount']} ex {ex}")
    actual.sort(key=lambda d: d['exDate'], reverse=True)
    actual = actual[:13]
    if not actual: continue
    latest = actual[0]
    y, m = int(latest['exDate'][:4]), int(latest['exDate'][5:7])
    est = []
    for _ in range(3):
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        rec = month_end(y, m)
        est.append(dict(exDate=rec.isoformat(), payDate=pay_date(rec).isoformat(), amount=latest['amount'], projected=True))
    new = sorted(est, key=lambda d: d['exDate'], reverse=True) + actual
    if new != f.get('distributions'):
        f['distributions'] = new; changed += 1
    f['latestDist'] = latest['amount']
    if f.get('price'):
        f['distributionYield'] = round(latest['amount'] * 12 / f['price'] * 100, 2)

json.dump(cat, open(path, 'w', encoding='utf-8'), separators=(',', ':'), ensure_ascii=False)
print(f'{changed} hand-added fund(s) with new distributions')
