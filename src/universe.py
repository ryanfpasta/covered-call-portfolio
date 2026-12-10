"""Build the "any security" universe: every TSX, TSX Venture and US-listed stock, ETF, trust or preferred share
that has paid a distribution in the last 15 months, from Yahoo Finance. The dashboard (which can't call Yahoo
itself: Yahoo sends no CORS headers) reads these static files from the website when someone searches for or
holds a security that isn't one of the covered call funds in data/catalog.json.

Usage:  python3 universe.py [--max-charts N]
Run each evening by .github/workflows/universe.yml (GitHub's servers can reach Yahoo; Claude's container can't).

Writes data/universe/
  symbols.json   every listed symbol we look at (TSX + TSXV company directory, Nasdaq Trader symbol files)
  index.json     the payers, one compact row each, for search: see ROW below
  prices.json    today's price and previous close for every payer (small: the app reads it on start-up)
  sec/<KEY>.json one file per payer in the catalog's fund shape: distributions (2 years + estimates) and
                 2 years of daily closes (for the holding editor's "Bought" date)

Keys: Canadian listings keep their TSX symbol (ENB, REI.UN, BCE.PR.A), like the covered call catalog.
US listings get ".US" (JEPI.US, O.US), so ENB on the TSX and ENB on the NYSE stay apart.

Yahoo gives ex-dividend dates, not pay dates. A pay date is estimated from the security's own gap between
Yahoo's latest ex-date and pay date (dividendDate) when it has one, else 5 days for funds and 15 for stocks;
those rows carry payEst: true. Estimates repeat the latest payment, like the hand-added funds (extra_funds.py).
"""
import argparse, datetime, math, zlib, http.cookiejar, json, os, re, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

here = os.path.dirname(os.path.abspath(__file__))
root = os.path.join(here, '..')
out_dir = os.path.join(root, 'data', 'universe')
sec_dir = os.path.join(out_dir, 'sec')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
TZ = ZoneInfo('America/New_York')
NOW = datetime.datetime.now(datetime.timezone.utc)
TODAY = NOW.astimezone(TZ).date()
PERIODS = {52: 'Weekly', 24: 'Semi-Monthly', 12: 'Monthly', 4: 'Quarterly', 2: 'Semi-Annual', 1: 'Annual'}

ap = argparse.ArgumentParser()
ap.add_argument('--max-charts', type=int, default=7000, help='most Yahoo charts to fetch in one run')
ap.add_argument('--refresh-days', type=int, default=7, help='re-fetch a payer\'s chart at least this often')
ap.add_argument('--offline', action='store_true',
                help='no network: re-derive frequency, yield, estimates and chart symbols of the saved files only')
args = ap.parse_args()

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

def get(url, timeout=30, tries=3, headers=None):
    err = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': '*/*', **(headers or {})})
            with opener.open(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            err = e
            if e.code == 404: break
            time.sleep(3 + 6 * attempt if e.code == 429 else 1 + 2 * attempt)
        except Exception as e:
            err = e; time.sleep(1 + 2 * attempt)
    raise err

def load(path, fallback):
    try: return json.load(open(path, encoding='utf-8'))
    except Exception: return fallback

def dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    json.dump(obj, open(tmp, 'w', encoding='utf-8'), separators=(',', ':'), ensure_ascii=False)
    os.replace(tmp, path)

def fname(key): return key.replace('/', '_') + '.json'

# ---------------------------------------------------------------- symbol lists
SKIP_NAME = re.compile(r'\b(warrants?|rights?|units? \(|subscription receipts?|debentures?|notes? due|%\s*notes?)\b', re.I)

def canada():
    out = []
    for board, suffix, exch in (('tsx', '.TO', 'TSX'), ('tsxv', '.V', 'TSXV')):
        j = json.loads(get(f'https://www.tsx.com/json/company-directory/search/{board}/%5E*', timeout=60))
        for co in j.get('results') or []:
            for ins in co.get('instruments') or [{'symbol': co.get('symbol'), 'name': co.get('name')}]:
                s = str(ins.get('symbol') or '').strip().upper()
                if not s or re.search(r'\.(DB|WT|RT|NT|SR|W)(\.[A-Z])?$', s): continue
                # Yahoo: BCE.PR.A -> BCE-PA.TO, REI.UN -> REI-UN.TO, HBF.U -> HBF-U.TO
                y = re.sub(r'\.PR\.([A-Z0-9]+)$', r'-P\1', s).replace('.', '-') + suffix
                out.append({'key': s, 'y': y, 'name': co.get('name') or ins.get('name') or s, 'ex': exch})
    return out

def us():
    out = []
    t = get('https://www.nasdaqtrader.com/dynamic/symdir/nasdaqlisted.txt', timeout=60).decode('utf-8', 'replace')
    for line in t.splitlines()[1:]:
        p = line.split('|')
        if len(p) < 8 or p[3] != 'N' or p[0].startswith('File Creation'): continue
        if not re.fullmatch(r'[A-Z]{1,5}', p[0]) or SKIP_NAME.search(p[1]): continue
        out.append({'key': p[0] + '.US', 'y': p[0], 'name': p[1], 'ex': 'Nasdaq', 'etf': p[6] == 'Y'})
    t = get('https://www.nasdaqtrader.com/dynamic/symdir/otherlisted.txt', timeout=60).decode('utf-8', 'replace')
    exch = {'A': 'NYSE American', 'N': 'NYSE', 'P': 'NYSE Arca', 'Z': 'Cboe BZX', 'V': 'IEX'}
    for line in t.splitlines()[1:]:
        p = line.split('|')
        if len(p) < 8 or p[6] != 'N' or p[0].startswith('File Creation'): continue
        s = p[0]
        if not re.fullmatch(r'[A-Z]{1,5}(\.[A-Z])?', s) or SKIP_NAME.search(p[1]): continue   # skips preferreds ($), warrants
        out.append({'key': s + '.US', 'y': s.replace('.', '-'), 'name': p[1], 'ex': exch.get(p[2], p[2]), 'etf': p[4] == 'Y'})
    return out

catalog = {f['ticker'].upper() for f in load(os.path.join(root, 'data', 'catalog.json'), {'funds': []})['funds']}
for x in load(os.path.join(root, 'data', 'extra-funds.json'), {'funds': []})['funds']:
    catalog.add(x['fund']['ticker'].upper())

old_syms = load(os.path.join(out_dir, 'symbols.json'), {})
syms = {}
for name, fn in (('canada', canada), ('us', us)):
    if args.offline: syms[name] = old_syms.get(name) or []; continue
    try:
        got = fn(); print(f'{name}: {len(got)} listed symbols')
        if len(got) < 500: raise RuntimeError('list looks truncated')
        syms[name] = got
    except Exception as e:
        print(f'{name}: symbol list failed ({e}); using the last saved list', file=sys.stderr)
        syms[name] = old_syms.get(name) or []
if not args.offline: dump(os.path.join(out_dir, 'symbols.json'), {'updated': NOW.strftime('%Y-%m-%dT%H:%M:%SZ'), **syms})
listed = [s for lst in syms.values() for s in lst if s['key'] not in catalog]
by_key = {s['key']: s for s in listed}
print(f'{len(listed)} symbols to check (covered call catalog funds left out)')

# ---------------------------------------------------------------- Yahoo quotes (batches of 100, needs a crumb)
crumb = None
if not args.offline:
  try:
    try: get('https://fc.yahoo.com/', tries=1)
    except Exception: pass   # a 404 that still sets the cookie
    crumb = get('https://query2.finance.yahoo.com/v1/test/getcrumb', tries=2).decode().strip()
    if not crumb or '<' in crumb or len(crumb) > 40: crumb = None
  except Exception as e:
    print(f'no Yahoo crumb ({e}): quotes skipped, charts only', file=sys.stderr)

FIELDS = ('quoteType,longName,shortName,currency,regularMarketPrice,regularMarketPreviousClose,regularMarketTime,'
          'trailingAnnualDividendRate,dividendRate,dividendYield,exDividendDate,dividendDate,fiftyTwoWeekHigh,fiftyTwoWeekLow,'
          'marketCap,netAssets,netExpenseRatio,fundFamily,trailingAnnualDividendYield,yield')
quotes = {}
def quote_batch(batch):
    url = ('https://query2.finance.yahoo.com/v7/finance/quote?symbols=' + urllib.parse.quote(','.join(s['y'] for s in batch))
           + '&fields=' + FIELDS + '&crumb=' + urllib.parse.quote(crumb))
    try: return json.loads(get(url))['quoteResponse']['result']
    except Exception as e: print(f'  quote batch failed: {e}', file=sys.stderr); return []
if crumb:
    batches = [listed[i:i + 100] for i in range(0, len(listed), 100)]
    with ThreadPoolExecutor(max_workers=4) as ex:
        for res in ex.map(quote_batch, batches):
            for q in res: quotes[q.get('symbol')] = q
    print(f'{len(quotes)} quotes from Yahoo')
    if len(quotes) < 0.5 * len(listed): print('few quotes came back', file=sys.stderr)

# ---------------------------------------------------------------- who to chart
old_index = load(os.path.join(out_dir, 'index.json'), {'rows': []})
known = {r[0] for r in old_index.get('rows') or []}
def detail(key): return load(os.path.join(sec_dir, fname(key)), None)
def pays(q):
    # Yahoo's quote leaves the dividend rate blank for most ETFs and funds, so those are always charted
    return bool(q) and ((q.get('trailingAnnualDividendRate') or 0) > 0 or (q.get('dividendRate') or 0) > 0
                        or (q.get('trailingAnnualDividendYield') or 0) > 0 or (q.get('yield') or 0) > 0
                        or q.get('quoteType') in ('ETF', 'MUTUALFUND', 'CLOSEDEND'))

want = []   # (priority, key)
for s in listed:
    q = quotes.get(s['y']); k = s['key']
    if quotes and not pays(q) and k not in known: continue      # quotes say it pays nothing: skip
    d = detail(k) if k in known else None
    if d is None: want.append((0 if pays(q) else 2, k)); continue
    age = (TODAY - datetime.date.fromisoformat(d.get('fetched', '2000-01-01'))).days
    last_ex = max((x['exDate'] for x in d.get('distributions') or [] if not x.get('projected')), default='')
    qex = q and q.get('exDividendDate')
    new_ex = bool(qex) and datetime.datetime.fromtimestamp(qex, TZ).date().isoformat() > last_ex and \
        datetime.datetime.fromtimestamp(qex, TZ).date() <= TODAY
    cl = d.get('closes') or {}
    if new_ex: want.append((0, k))
    elif len(cl.get('close') or []) < 250 and 'monthsTried' not in cl: want.append((1, k))   # look for monthly bars once
    # each payer's own day of the week, so about a seventh are re-fetched each night instead of all at once
    elif age >= args.refresh_days or (age >= 1 and zlib.crc32(k.encode()) % 7 == TODAY.weekday()): want.append((1, k))
want.sort()
todo = [] if args.offline else [k for _, k in want][:args.max_charts]
print(f'{len(want)} charts due, fetching {len(todo)}')

# ---------------------------------------------------------------- charts -> detail files
def day(ts): return datetime.datetime.fromtimestamp(ts, TZ).date()

def infer_ppy(exdates):
    """Payments per year from the typical (median) gap between the latest ex-dates. A median of the last four
    gaps shrugs off a hole in Yahoo's record (FTN.PR.A: a year of monthly payments missing) and one-off
    specials, and follows a change of schedule (monthly to quarterly), which a count over the last year or an
    average over the whole span don't: they made monthly payers look quarterly or semi-annual."""
    if len(exdates) < 2: return 1 if exdates else None
    gaps = [(b - a).days for a, b in zip(exdates, exdates[1:]) if (b - a).days > 0][-4:]
    gaps.sort()
    if not gaps: return 1
    m = len(gaps) // 2
    med = gaps[m] if len(gaps) % 2 else (gaps[m - 1] + gaps[m]) / 2
    if len(gaps) >= 3 and sum(1 for g in gaps if 0.65 * med <= g <= 1.5 * med) >= 3:
        return min(PERIODS, key=lambda k: abs(math.log(k * med / 365)))
    # too few regular gaps to trust (two payments close together each December, say): count the last year's
    yr = [d for d in exdates if (TODAY - d).days <= 380]
    if len(yr) >= 2 and (TODAY - exdates[-1]).days < 600 and (exdates[-1] - exdates[0]).days >= 330: n = len(yr)
    else: n = 365 / max(1, (exdates[-1] - exdates[0]).days / (len(exdates) - 1))
    return min(PERIODS, key=lambda k: abs(k - n))

def holes(exdates, ppy):
    """Stretches where Yahoo's record skips regular payments: [last ex-date before, first after, about how many missing]."""
    if not ppy or ppy < 4 or len(exdates) < 3: return []
    step, out = 365 / ppy, []
    for a, b in zip(exdates, exdates[1:]):
        n = round((b - a).days / step) - 1
        if (b - a).days > 1.75 * step and n >= 1: out.append([a.isoformat(), b.isoformat(), n])
    return out

def estimates(last, nxt, ppy, lag, amount):
    est, step = [], 365 / (ppy or 1)
    for i in range(3 if (ppy or 1) >= 12 else 2 if (ppy or 1) >= 4 else 1):
        e = nxt if (i == 0 and nxt) else last + datetime.timedelta(days=round(step))
        if e.weekday() >= 5: e -= datetime.timedelta(days=e.weekday() - 4)
        est.append(dict(exDate=e.isoformat(), payDate=(e + datetime.timedelta(days=lag)).isoformat(), amount=amount,
                        projected=True, payEst=True))
        last = e
    return est

def tv_symbol(key, exch, ysym):
    """TradingView symbol. TradingView writes TSX preferreds like the TSX does (TSX:FTN.PR.A), not like Yahoo (FTN-PA)."""
    tv = {'TSX': 'TSX', 'TSXV': 'TSXV', 'Nasdaq': 'NASDAQ', 'NYSE': 'NYSE', 'NYSE American': 'AMEX',
          'NYSE Arca': 'AMEX', 'Cboe BZX': 'CBOE', 'IEX': 'NYSE'}.get(exch, 'NYSE')
    if key.endswith('.US'): return tv + ':' + ysym.replace('-', '.')
    return tv + ':' + key

def refit(f):
    """Re-derive frequency, yield, estimates, holes and the chart symbol from a saved record's own payments,
    so fixes reach every saved security each night without fetching its chart again."""
    acts = sorted((x for x in f.get('distributions') or [] if not x.get('projected')), key=lambda x: x['exDate'])
    if not acts: return f
    ex = [datetime.date.fromisoformat(x['exDate']) for x in acts]
    ppy = infer_ppy(ex)
    old_ppy = {v: k for k, v in PERIODS.items()}.get(f.get('frequency'))
    est = [x for x in f['distributions'] if x.get('projected')]
    if ppy != old_ppy or not est:
        est = estimates(ex[-1], None, ppy, f.get('payLag') or 15, acts[-1]['amount'])
    f['distributions'] = sorted(est + acts, key=lambda d: d['exDate'], reverse=True)
    f['frequency'] = PERIODS.get(ppy, '')
    f['latestDist'] = acts[-1]['amount']
    if f.get('price'): f['distributionYield'] = round(f['latestDist'] * (ppy or 1) / f['price'] * 100, 2)
    h = holes(ex, ppy)
    if h: f['holes'] = h
    else: f.pop('holes', None)
    s = by_key.get(f['ticker'])
    f['tv'] = tv_symbol(f['ticker'], s['ex'] if s else f.get('exchange'), f.get('yahoo') or '')
    return f

TYPE = {'EQUITY': 'Stock', 'ETF': 'ETF', 'MUTUALFUND': 'Fund', 'CLOSEDEND': 'Closed-end fund'}
def kind_of(s, q, meta):
    t = (q or {}).get('quoteType') or meta.get('instrumentType') or ''
    if s.get('etf') or t == 'ETF' or re.search(r'\bETF\b', s['name']): return 'ETF'
    if re.search(r'\.PR\.', s['key']) or (t == 'EQUITY' and re.search(r'\bpref', s['name'], re.I)): return 'Preferred share'
    if t == 'EQUITY' and re.search(r'\.UN$', s['key']): return 'Trust units'
    return TYPE.get(t, 'Stock')

def monthly(ysym, before):
    """Monthly bars (10 years) for a listing whose daily history on Yahoo is short: Yahoo keeps only weeks of
    daily prices for some TSX preferreds (TRP.PR.A, BPYP.PR.A, BNPR.PR.C) but years of monthly ones. Each bar
    is dated on its month's last day (or the day before the daily prices start) and carries that month's
    open, high, low and close. None when Yahoo has fewer than three months before the daily prices."""
    try:
        r = json.loads(get('https://query2.finance.yahoo.com/v8/finance/chart/' + urllib.parse.quote(ysym)
                           + '?range=10y&interval=1mo', timeout=25))['chart']['result'][0]
    except Exception:
        return None
    q = ((r.get('indicators') or {}).get('quote') or [{}])[0]
    cl, op, hi, lo = (q.get(x) or [] for x in ('close', 'open', 'high', 'low'))
    stop = datetime.date.fromisoformat(before)
    out = {}
    for i, t in enumerate(r.get('timestamp') or []):
        c = cl[i] if i < len(cl) else None
        if not t or not c: continue
        d1 = day(t + 43200).replace(day=1)          # the bar's month (Yahoo stamps it at the month's start)
        if d1 >= stop.replace(day=1): continue      # the daily prices cover this month
        end = (d1.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)
        g = lambda a: round(a[i], 4) if i < len(a) and a[i] else round(c, 4)
        out[min(end, stop - datetime.timedelta(days=1)).isoformat()] = (round(c, 4), g(op), max(g(hi), g(op), round(c, 4)), min(g(lo), g(op), round(c, 4)))
    if len(out) < 3: return None
    ds = sorted(out)
    return {'to': ds, 'close': [out[d][0] for d in ds], 'open': [out[d][1] for d in ds],
            'high': [out[d][2] for d in ds], 'low': [out[d][3] for d in ds]}

def build(k):
    s = by_key[k]; q = quotes.get(s['y']) or {}
    try:
        res = json.loads(get('https://query2.finance.yahoo.com/v8/finance/chart/' + urllib.parse.quote(s['y'])
                             + '?range=2y&interval=1d&events=div%7Csplit', timeout=25))['chart']['result'][0]
    except Exception as e:
        return k, None, f'{e}'
    meta = res.get('meta') or {}
    px = meta.get('regularMarketPrice')
    divs = sorted(((day(v['date']), v['amount']) for v in ((res.get('events') or {}).get('dividends') or {}).values()
                   if v.get('amount')), key=lambda x: x[0])
    if not px or not divs or (TODAY - divs[-1][0]).days > 460:
        return k, False, None      # not a current payer
    ts = res.get('timestamp') or []
    qd = ((res.get('indicators') or {}).get('quote') or [{}])[0]
    cl = qd.get('close') or []
    op, hi, lo = qd.get('open') or [], qd.get('high') or [], qd.get('low') or []
    rows, seen, ohl = [], set(), []
    for i, (t, c) in enumerate(zip(ts, cl)):
        if not t or not c: continue
        d = day(t).isoformat()
        if d in seen: continue
        g = lambda a: round(a[i], 4) if i < len(a) and a[i] else round(c, 4)
        seen.add(d); rows.append((d, round(c, 4))); ohl.append((g(op), max(g(hi), g(op), round(c, 4)), min(g(lo), g(op), round(c, 4))))
    hist = None
    if rows:
        d0 = datetime.date.fromisoformat(rows[0][0])
        # open/high/low too, for the fund page's candlestick chart
        hist = {'ccy': meta.get('currency') or 'USD', 'from': rows[0][0],
                'days': [(datetime.date.fromisoformat(d) - d0).days for d, _ in rows], 'close': [c for _, c in rows],
                'open': [x[0] for x in ohl], 'high': [x[1] for x in ohl], 'low': [x[2] for x in ohl]}
    if hist is not None and len(rows) < 250:
        m = monthly(s['y'], rows[0][0])
        if m: hist['months'] = m
        hist['monthsTried'] = TODAY.isoformat()
    year = [c for d, c in rows if (TODAY - datetime.date.fromisoformat(d)).days <= 365]
    prev = rows[-2][1] if len(rows) >= 2 else None
    if rows and rows[-1][0] < day(meta.get('regularMarketTime') or 0).isoformat(): prev = rows[-1][1]
    kind = kind_of(s, q, meta)
    fund_like = kind in ('ETF', 'Fund', 'Closed-end fund')
    ex_dates = [d for d, _ in divs]
    ppy = infer_ppy(ex_dates)
    # pay-date lag: Yahoo's dividendDate (pay date) vs exDividendDate for the same payment, when both look sane
    lag = 5 if fund_like else 15
    xd, pd = q.get('exDividendDate'), q.get('dividendDate')
    if xd and pd:
        g = (day(pd) - day(xd)).days
        if 0 <= g <= 75: lag = g
    dists = [dict(exDate=d.isoformat(), payDate=(d + datetime.timedelta(days=lag)).isoformat(),
                  amount=round(a, 6), projected=False, payEst=True) for d, a in divs]
    # Yahoo's pay date for the latest payment is exact
    if xd and pd and dists and dists[-1]['exDate'] == day(xd).isoformat():
        dists[-1]['payDate'] = day(pd).isoformat(); dists[-1].pop('payEst')
    latest = dists[-1]['amount']
    nxt = day(xd) if xd and day(xd) > divs[-1][0] else None     # next ex-date Yahoo already knows
    est = estimates(divs[-1][0], nxt, ppy, lag, latest)
    dists = sorted(est + dists, key=lambda d: d['exDate'], reverse=True)
    ccy = (meta.get('currency') or q.get('currency') or ('CAD' if not k.endswith('.US') else 'USD')).upper()
    name = q.get('longName') or q.get('shortName') or s['name']
    if kind == 'Preferred share' and 'pref' not in name.lower():
        m = re.search(r'\.PR\.([A-Z0-9]+)$', k)
        name += f" (preferred shares{', series ' + m.group(1) if m else ''})"
    exch = s['ex']
    f = {
        'ticker': k, 'symbol': k[:-3] if k.endswith('.US') else k, 'name': name,
        'provider': q.get('fundFamily') or kind, 'exchange': exch, 'category': kind, 'sectors': [kind],
        'strategy': None, 'kind': kind, 'currency': ccy, 'price': round(px, 4), 'prevClose': prev,
        'wkHigh': round(max(year + [px]), 4) if year else meta.get('fiftyTwoWeekHigh'),
        'wkLow': round(min(year + [px]), 4) if year else meta.get('fiftyTwoWeekLow'),
        'priceDate': day(meta['regularMarketTime']).isoformat() if meta.get('regularMarketTime') else None,
        'distributionYield': round(latest * (ppy or 1) / px * 100, 2),
        'mer': round(q['netExpenseRatio'], 2) if fund_like and isinstance(q.get('netExpenseRatio'), (int, float)) else None,
        'aum': q.get('netAssets') if fund_like else None, 'aumCurrency': ccy,
        'marketCap': q.get('marketCap') if not fund_like else None,
        'coverage': None, 'coverageText': None, 'moneyness': None, 'moneynessOtmPct': None,
        'leverage': None, 'leverageText': None,
        'frequency': PERIODS.get(ppy, ''), 'latestDist': latest, 'distStreak': None,
        'inception': None, 'holdingsCount': None,
        'website': 'https://finance.yahoo.com/quote/' + urllib.parse.quote(s['y']) + '/',
        'url': 'https://finance.yahoo.com/quote/' + urllib.parse.quote(s['y']) + '/', 'sourceName': 'Yahoo Finance',
        'yahoo': s['y'], 'tv': tv_symbol(k, exch, s['y']), 'universe': True, 'payLag': lag,
        'distributions': dists, 'fetched': TODAY.isoformat(),
    }
    h = holes(ex_dates, ppy)
    if h: f['holes'] = h
    return k, f, hist

def row(f):   # index row: key, name, kind, exchange, currency, price, yield %, frequency
    return [f['ticker'], f['name'], f['kind'], f['exchange'], f['currency'], f['price'], f['distributionYield'], f['frequency']]

def trim_months(m, before):
    """Monthly bars dated before the daily prices start."""
    keep = [i for i, d in enumerate(m['to']) if d < before]
    return {x: [m[x][i] for i in keep] for x in m} if len(keep) >= 3 else None

def keep_old_days(old, new):
    """Yahoo keeps only a few weeks of prices for some listings (FTN.PR.A, TRP.PR.A): keep the days saved on
    earlier nights that Yahoo no longer returns, so their charts grow day by day."""
    if not new or not old or old.get('ccy') != new.get('ccy') or len(new['close']) >= 250: return new
    def rows(h):
        d0 = datetime.date.fromisoformat(h['from']); c = h['close']; o = len(h.get('open') or []) == len(c)
        return {(d0 + datetime.timedelta(days=x)).isoformat(): (c[i], h['open'][i] if o else c[i], h['high'][i] if o else c[i], h['low'][i] if o else c[i])
                for i, x in enumerate(h['days'])}
    r = {d: v for d, v in rows(old).items() if d < new['from']}; r.update(rows(new))
    days = sorted(r); d0 = datetime.date.fromisoformat(days[0])
    out = {'ccy': new['ccy'], 'from': days[0], 'days': [(datetime.date.fromisoformat(d) - d0).days for d in days],
           'close': [r[d][0] for d in days], 'open': [r[d][1] for d in days], 'high': [r[d][2] for d in days], 'low': [r[d][3] for d in days]}
    if new.get('months'): out['months'] = trim_months(new['months'], out['from'])
    if new.get('monthsTried'): out['monthsTried'] = new['monthsTried']
    return out

done = fails = dropped = 0
os.makedirs(sec_dir, exist_ok=True)
with ThreadPoolExecutor(max_workers=6) as ex:
    for k, f, extra in ex.map(build, todo):
        if f is None: fails += 1; continue
        if f is False:
            dropped += 1
            try: os.remove(os.path.join(sec_dir, fname(k)))
            except FileNotFoundError: pass
            continue
        prior = load(os.path.join(sec_dir, fname(k)), {}).get('closes')
        f['closes'] = keep_old_days(prior, extra)
        if f['closes'] and len(f['closes']['close']) < 250 and not f['closes'].get('months') and (prior or {}).get('months'):
            f['closes']['months'] = trim_months(prior['months'], f['closes']['from'])   # Yahoo's monthly bars didn't come back tonight: keep the last ones
        dump(os.path.join(sec_dir, fname(k)), f); done += 1
print(f'charts: {done} saved, {dropped} not paying, {fails} failed')

# ---------------------------------------------------------------- index + prices from every detail file, today's quote on top
rows, prices = [], {}
old_prices = load(os.path.join(out_dir, 'prices.json'), {}).get('prices') or {}
for fn_ in sorted(os.listdir(sec_dir)):
    if not fn_.endswith('.json'): continue
    f = load(os.path.join(sec_dir, fn_), None)
    if not f or f['ticker'] not in by_key:
        try: os.remove(os.path.join(sec_dir, fn_))
        except Exception: pass
        continue
    refit(f)   # saved only when the fix changes something, not for today's price (that's prices.json)
    if json.dumps(f, separators=(',', ':'), ensure_ascii=False) != open(os.path.join(sec_dir, fn_), encoding='utf-8').read():
        dump(os.path.join(sec_dir, fn_), f)
    q = quotes.get(f['yahoo'])
    if args.offline and f['ticker'] in old_prices:   # keep the last run's prices
        p = old_prices[f['ticker']]; q = {'regularMarketPrice': p[0], 'regularMarketPreviousClose': p[1]}
    if q and q.get('regularMarketPrice'):
        px = q['regularMarketPrice']
        f['price'] = round(px, 4)
        f['prevClose'] = q.get('regularMarketPreviousClose') or f.get('prevClose')
        if q.get('regularMarketTime'): f['priceDate'] = day(q['regularMarketTime']).isoformat()
        ppy = {v: k for k, v in PERIODS.items()}.get(f['frequency'], 1)
        f['distributionYield'] = round(f['latestDist'] * ppy / px * 100, 2)
    rows.append(row(f))
    prices[f['ticker']] = [f['price'], f.get('prevClose'), f.get('priceDate')]
rows.sort(key=lambda r: r[0])
meta = {'updated': old_index.get('updated'), 'asOf': old_index.get('asOf'), 'source': 'Yahoo Finance', 'count': len(rows)} \
    if args.offline else {'updated': NOW.strftime('%Y-%m-%dT%H:%M:%SZ'), 'asOf': TODAY.isoformat(), 'source': 'Yahoo Finance', 'count': len(rows)}
dump(os.path.join(out_dir, 'index.json'), {**meta, 'cols': ['key', 'name', 'kind', 'exchange', 'currency', 'price', 'yield', 'frequency'], 'rows': rows})
if not args.offline: dump(os.path.join(out_dir, 'prices.json'), {**meta, 'prices': prices})
print(f'universe: {len(rows)} distribution payers ({sum(1 for r in rows if r[0].endswith(".US"))} US, '
      f'{sum(1 for r in rows if not r[0].endswith(".US"))} Canadian), as of {TODAY}')
