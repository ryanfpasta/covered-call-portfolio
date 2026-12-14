"""Build data/catalog.json, the covered call fund catalog, from Yahoo Finance and our own fund list.

Usage:  python3 funds.py [--check old-catalog.json]
Run each evening by .github/workflows/refresh-data.yml before prices.py (GitHub's servers can reach Yahoo;
Claude's container can't).

Inputs
  data/funds.json        the funds we list (ticker, exchange) plus any facts kept by hand (category, coverage,
                         moneyness, leverage, website, distCurrency). Hand-kept values always win.
  data/extra-funds.json  funds added by hand with their own data (e.g. Canadian Banc Corp., BK): kept as they are
                         (extra_funds.py keeps their distributions current).
From Yahoo, per fund: v7 quote (name, fund family, net assets, expense ratio, latest ex-date and pay date),
v10 quoteSummary (fund profile and key statistics, which fill gaps in the quote) and v8 chart (3 years of
daily bars with dividend events: the distribution record, 52-week range, first trade date).

Distributions: Yahoo gives ex-dates and amounts, not pay dates. A pay date is the ex-date plus the fund's own
gap between Yahoo's latest ex-date and pay date when Yahoo has both, else the provider's usual gap, else 7 days
(rows carry payEst: true). Estimates for the next few payments repeat the latest one (projected: true).
Yield = latest payment x payments a year / price (the page uses the usual payout instead if the latest is a one-off).
A fund Yahoo doesn't answer for keeps its row from the previous catalog. Nothing is written if fewer than
80% of funds came back.
"""
import argparse, datetime, http.cookiejar, json, os, re, statistics, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

here = os.path.dirname(os.path.abspath(__file__))
root = os.path.join(here, '..')
CAT_PATH = os.path.join(root, 'data', 'catalog.json')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
TZ = ZoneInfo('America/Toronto')
NOW = datetime.datetime.now(datetime.timezone.utc)
TODAY = NOW.astimezone(TZ).date()
PERIODS = {52: 'Weekly', 24: 'Semi-Monthly', 12: 'Monthly', 4: 'Quarterly', 2: 'Semi-Annual', 1: 'Annual'}

ap = argparse.ArgumentParser()
ap.add_argument('--check', help='compare the result with this older catalog and print the differences')
ap.add_argument('--out', default=CAT_PATH)
args = ap.parse_args()

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
def get(url, tries=3, timeout=30):
    err = None
    for a in range(tries):
        try:
            with opener.open(urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': '*/*'}), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            err = e
            if e.code == 404: break
            time.sleep(3 + 6 * a if e.code == 429 else 1 + 2 * a)
        except Exception as e:
            err = e; time.sleep(1 + 2 * a)
    raise err

def load(path, fallback):
    try: return json.load(open(path, encoding='utf-8'))
    except Exception: return fallback

def raw(v):   # quoteSummary values come as {raw, fmt}
    return v.get('raw') if isinstance(v, dict) else v

def num(v):
    v = raw(v)
    return v if isinstance(v, (int, float)) and v == v else None

def day(ts): return datetime.datetime.fromtimestamp(ts, TZ).date()

def ysym(f): return f['ticker'].replace('.', '-') + ('.NE' if f.get('exchange') == 'CBOE' else '.TO')

# ---------------------------------------------------------------- our own classifications
FAMILY = [  # Yahoo fund family (or name) -> the short provider name people know
    (r'harvest', 'Harvest'), (r'global x|horizons', 'Global X'), (r'\bbmo\b', 'BMO'), (r'evolve', 'Evolve'),
    (r'purpose', 'Purpose'), (r'hamilton', 'Hamilton'), (r'ninepoint', 'Ninepoint'), (r'\bci\b|ci investments|ci global', 'CI'),
    (r'brompton', 'Brompton'), (r'blackrock|ishares', 'iShares'), (r'vanguard', 'Vanguard'), (r'cibc', 'CIBC'),
    (r'j\.?p\.? ?morgan', 'JPMorgan'), (r'\brbc\b|royal bank', 'RBC'), (r'national bank|\bnbi\b', 'National Bank'),
    (r'middlefield', 'Middlefield'), (r'fidelity', 'Fidelity'), (r'3iq', '3iQ'), (r'mulvihill', 'Mulvihill'),
    (r'quadravest', 'Quadravest'), (r'desjardins', 'Desjardins'), (r'mackenzie', 'Mackenzie'), (r'td asset|\btd\b.*etf', 'TD'),
    (r'invesco', 'Invesco'), (r'franklin', 'Franklin Templeton'), (r'picton', 'Picton Mahoney'), (r'manulife', 'Manulife'),
    (r'accelerate', 'Accelerate'), (r'starlight', 'Starlight'), (r'lysander', 'Lysander'), (r'emerge', 'Emerge'),
]
def provider_of(q, s, name, kind):
    if kind == 'CDR': return 'CDR'
    if kind == 'Stock': return 'Stock'
    fam = (q.get('fundFamily') or (s.get('fundProfile') or {}).get('family') or '') + ' | ' + name
    for pat, short in FAMILY:
        if re.search(pat, fam, re.I): return short
    return (q.get('fundFamily') or (name.split() or [''])[0]).split(' Inc')[0].strip()

HOME = {  # the provider's own site: a fund's page where the address follows a simple pattern, else the home page
    'Hamilton': 'https://hamiltonetfs.com/etf/{t}/', 'Global X': 'https://www.globalx.ca/product/{t}',
    'Harvest': 'https://harvestportfolios.com/etf/{t}/', 'Purpose': 'https://www.purposeinvest.com/',
    'BMO': 'https://www.bmogam.com/ca-en/advisors/etfs/', 'Evolve': 'https://evolveetfs.com/', 'Ninepoint': 'https://www.ninepoint.com/',
    'CI': 'https://www.ci.com/en/etfs', 'Brompton': 'https://www.bromptongroup.com/', 'iShares': 'https://www.blackrock.com/ca/investors/en',
    'Vanguard': 'https://www.vanguard.ca/', 'CIBC': 'https://www.cibc.com/en/asset-management.html', 'JPMorgan': 'https://am.jpmorgan.com/ca/en/asset-management/adv/',
    'RBC': 'https://www.rbcgam.com/', 'National Bank': 'https://www.nbinvestments.ca/', 'Middlefield': 'https://middlefield.com/',
    'Fidelity': 'https://www.fidelity.ca/', '3iQ': 'https://3iq.io/', 'Mulvihill': 'https://www.mulvihill.com/', 'Quadravest': 'https://www.quadravest.com/',
}
def provider_page(prov, t):
    u = HOME.get(prov)
    return u.replace('{t}', t.lower().replace('.', '-')) if u else None

CATS = [  # first match wins; name keywords -> category
    (r'bitcoin|ether(eum)?\b|crypto|solana|\bxrp\b|blockchain', 'Cryptocurrency'),
    (r'bond|treasury|t-?bill|fixed income|preferred|credit|money market|mortgage|aggregate', 'Fixed Income'),
    (r'balanced|asset allocation|multi-?asset|portfolio etf|growth etf portfolio|conservative', 'Multi-Asset'),
    (r'bank|banc|financial|lifeco|insurance|insurer', 'Financials & Banks'),
    (r'utilit|energy|oil|gas\b|pipeline|infrastructure|power|uranium|nuclear', 'Energy & Utilities'),
    (r'gold|silver|miners?\b|mining|metal|material|commodit|copper|lithium|battery', 'Materials & Commodities'),
    (r'health|pharma|biotech|medical', 'Healthcare'),
    (r'reit|real estate|propert', 'Real Estate'),
    (r'tech|semiconductor|\bai\b|artificial intelligence|innovation|cyber|cloud|software|fang|magnificent|internet', 'Technology'),
    (r'nasdaq', 'Nasdaq'),
    (r's&p 500|s&p500|\bsp 500\b', 'S&P 500'),
    (r'dow jones|russell|\bdow\b|s&p midcap|small.?cap', 'Other U.S. Indexes'),
    (r's&p/tsx 60|tsx 60|s&p/tsx composite|\btsx\b', 'TSX'),
    (r'industrial|transport|consumer|cyclical|homebuild|telecom|communication', 'Industrials & Cyclicals'),
    (r'international|global|world|europe|emerging|eafe|japan|china|india', 'Global & International'),
]
SINGLE = re.compile(r'shares etf|highshares|coreshares|-linked|\blinked\b|yield shares|single', re.I)
BRANDS = re.compile(r'^(global x|bmo|ci|harvest|evolve|purpose|hamilton|ninepoint|brompton|ishares|vanguard|cibc|rbc|td|'
                    r'jpmorgan|j\.p\. morgan|fidelity|middlefield|mulvihill|national bank|nbi|desjardins|mackenzie|invesco)\b\s*', re.I)
BROAD_SHARES = re.compile(r'diversified|equity shares|index|portfolio|\bu\.s\.|\bus\b', re.I)
def category_of(name, kind):
    name = BRANDS.sub('', name)
    if kind in ('CDR', 'Stock') or (SINGLE.search(name) and not BROAD_SHARES.search(name)): return 'Single Stock'
    for pat, c in CATS:
        if re.search(pat, name, re.I): return c
    return 'Broad Equity'

CC_WORDS = re.compile(r'covered call|call|yield|premium|enhanced|income|highpay|maximi[sz]er|option|buy.?write|0dte|split', re.I)
def kind_of(q, name, ticker, exchange=''):
    qt = q.get('quoteType') or ''
    # a company (not a fund) listed on Cboe Canada is a Canadian Depositary Receipt
    if exchange == 'CBOE' and not re.search(r'\b(etf|fund|trust|portfolio|shares)\b', name, re.I): return 'CDR'
    if re.search(r'\bCDR\b|depositary receipt', name, re.I): return 'CDR'
    if qt == 'EQUITY' and not re.search(r'\b(etf|fund|trust|split|corp\.? class a)\b', name, re.I): return 'Stock'
    return 'Fund'

def strategy_of(name, kind):
    if kind == 'CDR': return 'CDR'
    if kind == 'Stock': return 'Underlying Equity'
    tags = []
    if re.search(r'split', name, re.I): tags.append('Split Share')
    if re.search(r'0dte|daily', name, re.I): tags.append('0DTE')
    if re.search(r'portfolio|fund of funds', name, re.I): tags.append('Fund of Funds')
    if not CC_WORDS.search(name): tags.append('Reference ETF')
    return ', '.join(tags)

def hedging_of(name, ccy):
    if re.search(r'unhedged', name, re.I): return 'Unhedged'
    if re.search(r'hedged', name, re.I): return 'CAD-Hedged' if ccy == 'CAD' else 'Hedged'
    return ''

def leverage_of(name):
    m = re.search(r'(\d\.\d+)\s*x', name, re.I)
    if m: return round((float(m.group(1)) - 1) * 100), f'{round((float(m.group(1)) - 1) * 100)}'
    # "Enhanced" does not always mean borrowing, or 25%: leave it unstated until funds.json has the company's figure
    if re.search(r'\benhanced\b', name, re.I): return None, 'Not stated'
    return 0, 'None'

def clean_name(n):
    n = re.sub(r'\s+', ' ', n or '').strip()
    n = re.sub(r'\s*-\s*(ETF|Class [A-Z]|CAD|USD)( Units?)?$', '', n)
    return re.sub(r'\bYIELD MAXIMIZER\b', 'Yield Maximizer', re.sub(r'\bHAMILTON CHAMPIONS\b', 'Hamilton Champions', n))

# ---------------------------------------------------------------- inputs
listing = load(os.path.join(root, 'data', 'funds.json'), {'funds': []})['funds']
extra = load(os.path.join(root, 'data', 'extra-funds.json'), {'funds': []})['funds']
old = load(CAT_PATH, {'funds': []})
old_by = {f['ticker']: f for f in old.get('funds') or []}

try: get('https://fc.yahoo.com/', tries=1)
except Exception: pass
crumb = None
try:
    crumb = get('https://query2.finance.yahoo.com/v1/test/getcrumb').decode().strip()
    if '<' in crumb or len(crumb) > 40: crumb = None
except Exception as e:
    print(f'no Yahoo crumb ({e})', file=sys.stderr)
cq = '&crumb=' + urllib.parse.quote(crumb) if crumb else ''

quotes = {}
syms = [ysym(f) for f in listing]
for i in range(0, len(syms), 100):
    try:
        for q in json.loads(get('https://query2.finance.yahoo.com/v7/finance/quote?symbols=' + urllib.parse.quote(','.join(syms[i:i + 100])) + cq))['quoteResponse']['result']:
            quotes[q['symbol']] = q
    except Exception as e: print(f'quote batch failed: {e}', file=sys.stderr)

MODS = 'fundProfile,defaultKeyStatistics,summaryDetail,calendarEvents,topHoldings'
def fetch(f):
    s = ysym(f); out = {'quote': quotes.get(s) or {}}
    if crumb:
        try: out['summary'] = json.loads(get(f'https://query2.finance.yahoo.com/v10/finance/quoteSummary/{urllib.parse.quote(s)}?modules={MODS}{cq}'))['quoteSummary']['result'][0]
        except Exception: out['summary'] = {}
    try:
        out['chart'] = json.loads(get(f'https://query2.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(s)}?range=3y&interval=1d&events=div%7Csplit'))['chart']['result'][0]
    except Exception as e:
        out['err'] = str(e)
    return f['ticker'], out

with ThreadPoolExecutor(max_workers=4) as ex:
    got = dict(ex.map(fetch, listing))

# a CDR pays when its US company does, but Yahoo often has only the CDR's latest payment: take the payment
# schedule (payments a year) from the US listing's own dividend record
def us_ppy(f):
    g = got.get(f['ticker']) or {}
    nm = (g.get('quote') or {}).get('longName') or ((g.get('chart') or {}).get('meta') or {}).get('longName') or ''
    if kind_of(g.get('quote') or {}, nm, f['ticker'], f.get('exchange')) != 'CDR': return f['ticker'], None
    try:
        r = json.loads(get('https://query2.finance.yahoo.com/v8/finance/chart/' + urllib.parse.quote(f['ticker'].split('.')[0]) + '?range=2y&interval=1mo&events=div'))['chart']['result'][0]
        ds = sorted(day(v['date']) for v in ((r.get('events') or {}).get('dividends') or {}).values() if v.get('date'))
        return f['ticker'], infer_ppy(ds)
    except Exception: return f['ticker'], None

# ---------------------------------------------------------------- one fund
USDCAD = (old.get('fx') or {}).get('usdCad') or 1.37
def dist_fx(f, ccy):   # distributions declared in another currency than the units trade in (distCurrency)
    dc = f.get('distCurrency')
    if not dc or dc == ccy: return 1
    return 1 / USDCAD if (dc, ccy) == ('CAD', 'USD') else USDCAD

def infer_ppy(exdates):
    """Payments a year, from the median gap between the latest ex-dates (robust to a missed or extra payment).
    None with fewer than two payments."""
    if len(exdates) < 2: return None
    tail = exdates[-13:]
    gaps = sorted((b - a).days for a, b in zip(tail, tail[1:]))
    g = gaps[len(gaps) // 2]
    return 52 if g <= 10 else 24 if g <= 21 else 12 if g <= 45 else 4 if g <= 135 else 2 if g <= 250 else 1

def yahoo_lag(q, s):
    xd = q.get('exDividendDate') or num(((s.get('calendarEvents') or {}).get('exDividendDate')))
    pd = q.get('dividendDate') or num(((s.get('calendarEvents') or {}).get('dividendDate')))
    if xd and pd:
        g = (day(pd) - day(xd)).days
        if 0 <= g <= 60: return g, day(xd), day(pd)
    return None, (day(xd) if xd else None), None

def build(f, lag_default):
    """One fund in the catalog's shape, or None if Yahoo has no price for it."""
    t = f['ticker']; g = got.get(t) or {}
    res = g.get('chart')
    if not res: return None
    q, s = g.get('quote') or {}, g.get('summary') or {}
    meta = res.get('meta') or {}
    px = meta.get('regularMarketPrice')
    if not px or px <= 0: return None
    name = clean_name(q.get('longName') or meta.get('longName') or q.get('shortName') or t)
    kind = kind_of(q, name, t, f.get('exchange'))
    # .U units trade in US dollars (Yahoo labels some Cboe Canada ones CAD)
    ccy = 'USD' if t.endswith('.U') else (meta.get('currency') or q.get('currency') or 'CAD').upper()
    # Cboe Canada USD units: Yahoo's bars can be in CAD while the last trade is in USD (prices.py fixes the bars)
    divs = sorted(((day(v['date']), v['amount']) for v in ((res.get('events') or {}).get('dividends') or {}).values()
                   if v.get('date') and isinstance(v.get('amount'), (int, float)) and v['amount'] > 0))
    if f.get('distScale'): divs = [(d, round(a * f['distScale'], 4)) for d, a in divs]   # see data/funds.json
    lag, xd, pd = yahoo_lag(q, s)
    lag = lag if lag is not None else lag_default
    dists = [dict(exDate=d.isoformat(), payDate=(d + datetime.timedelta(days=lag)).isoformat(), amount=round(a, 6),
                  projected=False, payEst=True) for d, a in divs]
    if dists and xd and pd and dists[-1]['exDate'] == xd.isoformat():
        dists[-1]['payDate'] = pd.isoformat(); dists[-1].pop('payEst')
    ppy = infer_ppy([d for d, _ in divs]) or cdr_ppy.get(t)
    if f.get('frequency'): ppy = {v: k for k, v in PERIODS.items()}.get(f['frequency'], ppy)   # kept by hand
    freq = PERIODS.get(ppy, '') if ppy else ''
    known = bool(ppy)
    ppy = ppy or 12                     # one payment so far: estimates assume monthly, yield is left blank
    latest = dists[-1]['amount'] if dists else None
    if divs and (TODAY - divs[-1][0]).days <= 400:
        est, step, last = [], 365 / ppy, divs[-1][0]
        nxt = xd if xd and xd > last else None
        for i in range(3 if ppy >= 12 else 2 if ppy >= 4 else 1):
            e = nxt if (i == 0 and nxt) else last + datetime.timedelta(days=round(step))
            if e.weekday() >= 5: e -= datetime.timedelta(days=e.weekday() - 4)
            est.append(dict(exDate=e.isoformat(), payDate=(e + datetime.timedelta(days=lag)).isoformat(), amount=latest,
                            projected=True, payEst=True))
            last = e
        dists += est
    dists.sort(key=lambda d: d['exDate'], reverse=True)
    fp, ks, sd = s.get('fundProfile') or {}, s.get('defaultKeyStatistics') or {}, s.get('summaryDetail') or {}
    er = q.get('netExpenseRatio')
    if not isinstance(er, (int, float)):
        v = num((fp.get('feesExpensesInvestment') or {}).get('annualReportExpenseRatio'))
        er = v * 100 if v is not None else None
    if er is not None and not 0.03 <= er <= 6: er = None          # Yahoo sometimes has 0 or a stray tiny value
    aum = q.get('netAssets') or num(ks.get('totalAssets')) or num(sd.get('totalAssets'))
    if kind != 'Fund': aum = None
    # inception: Yahoo's fund inception date, else its first trade date (Yahoo's own data for many TSX listings
    # starts on 2012-01-24, so a first trade on or before then says nothing)
    # (BMO's fund inception dates on Yahoo are often a 2026 reorganization, so the earlier date wins)
    cands = [v for v in (num(ks.get('fundInceptionDate')), meta.get('firstTradeDate')) if v]
    first = min(cands) if cands else None
    before = bool(first) and day(first) <= datetime.date(2012, 1, 31)   # Yahoo's TSX data starts in Jan 2012
    lev, levText = leverage_of(name) if kind == 'Fund' else (0, 'None')
    cat = category_of(name, kind)
    yurl = 'https://finance.yahoo.com/quote/' + urllib.parse.quote(ysym(f)) + '/'
    prov = provider_of(q, s, name, kind)
    site = provider_page(prov, t)
    out = dict(ticker=t, name=name, provider=prov, exchange=f.get('exchange') or 'TSX',
        category=cat, sectors=[cat], strategy=strategy_of(name, kind), currency=ccy, currencyHedging=hedging_of(name, ccy),
        price=round(px, 4), prevClose=None, wkHigh=None, wkLow=None,
        distributionYield=round(latest * dist_fx(f, ccy) * ppy / px * 100, 2) if latest and known else None,
        mer=round(er, 2) if er is not None else None, aum=round(aum) if aum else None, aumCurrency=ccy if aum else 'CAD',
        coverage=None, coverageText='', moneyness='', moneynessOtmPct=None, leverage=lev, leverageText=levText,
        frequency=freq, latestDist=latest, distStreak=None,
        inception=day(first).isoformat() if first else None, **({'inceptionBefore': True} if before else {}), holdingsCount=None,
        website=site, shares=None, url=site or yurl, sourceName=prov if site else 'Yahoo Finance', src='yahoo', payLag=lag,
        distributions=dists)
    # Yahoo's top holdings (at most 10): [ticker, name, % of the fund]; keep the last list if Yahoo sends none
    top = [[h.get('symbol') or '', h.get('holdingName') or h.get('symbol') or '', round(num(h.get('holdingPercent')) * 100, 2)]
           for h in (s.get('topHoldings') or {}).get('holdings') or [] if num(h.get('holdingPercent'))]
    top = top or next((o.get('holdings') for o in old.get('funds', []) if o.get('ticker') == t), None)
    if top and kind == 'Fund': out['holdings'] = top
    # hand-kept facts in data/funds.json win
    for k, v in f.items():
        if k not in ('ticker', 'exchange'): out[k] = v
    if f.get('category') and 'sectors' not in f: out['sectors'] = [f['category']]
    if out.get('website'): out['url'], out['sourceName'] = out['website'], out['provider']
    return out

def prov_pre(f):
    g = got.get(f['ticker']) or {}; q = g.get('quote') or {}
    nm = q.get('longName') or ((g.get('chart') or {}).get('meta') or {}).get('longName') or ''
    return provider_of(q, g.get('summary') or {}, nm, kind_of(q, nm, f['ticker'], f.get('exchange')))
# a provider's usual pay-date gap, from the funds Yahoo has both dates for
lags = {}
for f in listing:
    g = got.get(f['ticker']) or {}
    l, _, _ = yahoo_lag(g.get('quote') or {}, g.get('summary') or {})
    if l is not None:
        lags.setdefault(prov_pre(f), []).append(l)
prov_lag = {p: round(statistics.median(v)) for p, v in lags.items() if len(v) >= 2}

with ThreadPoolExecutor(max_workers=4) as ex:
    cdr_ppy = {t: v for t, v in ex.map(us_ppy, listing) if v}

funds, kept, failed = [], 0, []
for f in listing:
    r = build(f, prov_lag.get(prov_pre(f), 7))
    if r is None:
        failed.append(f['ticker'])
        if f['ticker'] in old_by and old_by[f['ticker']].get('src') == 'yahoo': funds.append(old_by[f['ticker']]); kept += 1
        continue
    # prices.py owns today's price, previous close and 52-week range: keep its values between runs
    o = old_by.get(f['ticker']) or {}
    for k in ('prevClose', 'wkHigh', 'wkLow', 'priceDate'):
        if o.get(k) is not None: r[k] = o[k]
    if o.get('price') and o.get('priceDate'): r['price'] = o['price']
    if r['latestDist'] and r['price'] and r['frequency']:
        ppy = {v: k for k, v in PERIODS.items()}[r['frequency']]
        r['distributionYield'] = round(r['latestDist'] * dist_fx(r, r['currency']) * ppy / r['price'] * 100, 2)
    funds.append(r)
# other classes of the same fund (X, X.U, X.B, X.F): Yahoo often gives the fund's net assets on one class only
by_t = {r['ticker']: r for r in funds}
# A class whose Yahoo record has big holes (e.g. Global X's USD units) follows its main class: the main class's
# ex-dates, with amounts scaled by the two classes' payments on their latest shared ex-date (both from Yahoo).
year_ago = (TODAY - datetime.timedelta(days=365)).isoformat()
def paid(r): return [d for d in r['distributions'] if not d.get('projected')]
for r in funds:
    b = by_t.get(r['ticker'].split('.')[0])
    if '.' not in r['ticker'] or not b or b is r or r.get('manual') or r.get('distScale'): continue
    mine, base = paid(r), paid(b)
    n, nb = sum(d['exDate'] >= year_ago for d in mine), sum(d['exDate'] >= year_ago for d in base)
    if nb < 4 or n >= 0.75 * nb or not mine: continue
    shared = next(((m, x) for m in mine for x in base if m['exDate'] == x['exDate'] and x['amount']), None)
    if not shared: continue
    k = shared[0]['amount'] / shared[1]['amount']
    r['distributions'] = [dict(d, amount=round(d['amount'] * k, 6), payEst=True) for d in b['distributions']]
    r['frequency'], r['latestDist'], r['distFollows'] = b['frequency'], round(b['latestDist'] * k, 6), b['ticker']
    if r['price'] and r['frequency']:
        r['distributionYield'] = round(r['latestDist'] * {v: q for q, v in PERIODS.items()}[r['frequency']] / r['price'] * 100, 2)
    print(f"  {r['ticker']}: Yahoo has {n} payments in the last year vs {nb} for {b['ticker']}: follows {b['ticker']} x {k:.4f}")
for r in funds:
    if r.get('aum') or r.get('manual'): continue
    base = r['ticker'].split('.')[0]
    sib = [x for t, x in by_t.items() if t.split('.')[0] == base and x.get('aum') and x is not r]
    if sib: r['aum'], r['aumCurrency'], r['aumShared'] = sib[0]['aum'], sib[0]['aumCurrency'], True
print(f'{len(funds) - kept} of {len(listing)} funds from Yahoo ({kept} kept from the last catalog; failed: {", ".join(failed) or "none"})')
print('pay-date gap by provider:', prov_lag)
if len(funds) - kept < 0.8 * len(listing):
    sys.exit('too few funds came back: catalog left unchanged')

have = {f['ticker'] for f in funds}
for x in extra:
    t = x['fund']['ticker']
    if t in have: continue
    o = old_by.get(t) if (old_by.get(t) or {}).get('manual') else None
    # the kept copy has the latest prices and distributions; descriptive fields come from the seed
    funds.append(dict(o, **{k: x['fund'][k] for k in ('name', 'note', 'url', 'sourceName', 'website') if k in x['fund']}) if o else x['fund'])

# ---------------------------------------------------------------- what's inside a holding that is itself a fund
# A holding of 20% or more that is a fund gets that fund's own top holdings as a 4th element, so the page can
# show the stocks underneath (e.g. QDAY -> QMVP -> Alphabet, Apple ...). Stocks have no holdings and are skipped.
INSIDE_MIN = 20
ours = {f['ticker']: ysym(f) for f in listing}
seen = {}
def fund_top(sym):
    if sym not in seen:
        try:
            r = json.loads(get(f'https://query2.finance.yahoo.com/v10/finance/quoteSummary/{urllib.parse.quote(sym)}?modules=topHoldings{cq}'))['quoteSummary']['result'][0]
            seen[sym] = [[h.get('symbol') or '', h.get('holdingName') or h.get('symbol') or '', round(num(h.get('holdingPercent')) * 100, 2)]
                         for h in (r.get('topHoldings') or {}).get('holdings') or [] if num(h.get('holdingPercent'))]
        except Exception:
            seen[sym] = []
    return seen[sym]

def inside(ticker, name, hops=3):
    if not ticker: return []
    kept_list = next((f["holdings"] for f in listing if f["ticker"] == ticker and f.get("holdings")), None)
    if kept_list: return [h[:3] for h in kept_list[:10]]
    if ticker in ours: tries = [ours[ticker]]
    elif '.' in ticker: tries = [ticker]
    elif re.match(r'(hamilton|harvest|bmo|global x|purpose|evolve|brompton)\b', name, re.I): tries = [ticker + '.TO', ticker]
    else: tries = [ticker, ticker + '.TO']
    for sym in tries:
        top = fund_top(sym)
        if not top: continue
        # a fund that only holds another fund (QQCL -> QQCC -> QQQX): look one level further
        if len(top) == 1 and top[0][2] >= 90 and hops > 1: return inside(top[0][0], top[0][1], hops - 1) or []
        return top if len(top) > 1 else []
    return []

if crumb:
    for r in funds:
        if r.get('holdings'):
            r['holdings'] = [h[:3] + ([sub] if sub else []) for h in r['holdings']
                             for sub in [inside(h[0], h[1]) if h[2] >= INSIDE_MIN else h[3] if len(h) > 3 else []]]

cat = dict(asOf=old.get('asOf') or TODAY.isoformat(), updated=old.get('updated') or NOW.strftime('%Y-%m-%dT%H:%M:%S.000Z'),
           fx=old.get('fx') or {'usdCad': 1.0}, source='Yahoo Finance', pricesSource='Yahoo Finance',
           built=NOW.strftime('%Y-%m-%dT%H:%M:%SZ'), funds=funds)
json.dump(cat, open(args.out, 'w', encoding='utf-8'), separators=(',', ':'), ensure_ascii=False)
print(f'wrote {args.out}: {len(funds)} funds')

# ---------------------------------------------------------------- optional comparison with an older catalog
if args.check:
    holey = []
    ref = {f['ticker']: f for f in load(args.check, {'funds': []})['funds']}
    def rel(a, b): return abs(a - b) / max(abs(b), 1e-9)
    stats = {k: [0, 0, 0] for k in ('mer', 'aum', 'frequency', 'latestDist', 'yield', 'dists', 'inception', 'category')}
    bad = {k: [] for k in stats}
    for f in funds:
        r = ref.get(f['ticker'])
        if not r or f.get('manual'): continue
        def cmp(k, a, b, ok):
            if b in (None, '', []): return
            stats[k][0] += 1
            if a in (None, '', []): stats[k][2] += 1; bad[k].append(f'{f["ticker"]}: none vs {b}'); return
            if ok(a, b): stats[k][1] += 1
            else: bad[k].append(f'{f["ticker"]}: {a} vs {b}')
        cmp('mer', f['mer'], r.get('mer'), lambda a, b: abs(a - b) <= 0.06)
        cmp('aum', f['aum'], r.get('aum'), lambda a, b: rel(a, b) <= 0.15)
        cmp('frequency', f['frequency'], r.get('frequency'), lambda a, b: a == b)
        cmp('latestDist', f['latestDist'], r.get('latestDist'), lambda a, b: rel(a, b) <= 0.02)
        cmp('yield', f['distributionYield'], r.get('distributionYield'), lambda a, b: abs(a - b) <= 0.5)
        cmp('inception', f['inception'], r.get('inception'), lambda a, b: abs((datetime.date.fromisoformat(a) - datetime.date.fromisoformat(b)).days) <= 10)
        cmp('category', f['category'], r.get('category'), lambda a, b: a == b)
        mine = [d for d in f['distributions'] if not d.get('projected')]
        theirs = [d for d in r.get('distributions') or [] if not d.get('projected') and d.get('exDate')]
        if theirs:
            stats['dists'][0] += 1
            def near(a, b, n=4): return abs((datetime.date.fromisoformat(a) - datetime.date.fromisoformat(b)).days) <= n
            miss = [d for d in theirs if d['exDate'] >= (mine[-1]['exDate'] if mine else '9') and
                    not any(near(d['exDate'], m['exDate']) and rel(m['amount'], d['amount']) <= 0.02 for m in mine)]
            paygap = [abs((datetime.date.fromisoformat(m['payDate']) - datetime.date.fromisoformat(d['payDate'])).days)
                      for d in theirs for m in mine if d.get('payDate') and near(d['exDate'], m['exDate'])]
            past = [d for d in theirs if d['exDate'] <= TODAY.isoformat() and d['exDate'] >= (mine[-1]['exDate'] if mine else '9')]
            holes = [d for d in past if not any(near(d['exDate'], m['exDate']) for m in mine)]
            if holes: holey.append(f"{f['ticker']} {len(holes)}/{len(past)}")
            if not miss: stats['dists'][1] += 1
            else: bad['dists'].append(f'{f["ticker"]}: {len(miss)}/{len(theirs)} differ, e.g. {miss[0]["exDate"]} {miss[0]["amount"]}')
            f['_paygap'] = statistics.median(paygap) if paygap else None
    print('\nCLASSES (ticker: yahoo latest, events last yr, ppy | base latest, base events, price ratio)')
    for f in funds:
        if '.' not in f['ticker'] or f.get('manual'): continue
        b = by_t.get(f['ticker'].split('.')[0])
        n = sum(1 for d in f['distributions'] if not d.get('projected') and d['exDate'] >= (TODAY - datetime.timedelta(days=365)).isoformat())
        if b:
            nb = sum(1 for d in b['distributions'] if not d.get('projected') and d['exDate'] >= (TODAY - datetime.timedelta(days=365)).isoformat())
            print(f"  {f['ticker']}: {f['latestDist']} {n} {f['frequency']} | {b['latestDist']} {nb} {b['frequency']} px {f['price']}/{b['price']} ccy {f['currency']}/{b['currency']} ref {(ref.get(f['ticker']) or {}).get('latestDist')}")
    for t in ('NVDA', 'COIN', 'ATD', 'SU', 'PIC.A', 'HURA', 'KILO', 'HGGG', 'HHIS', 'HHIH', 'TDHE', 'HMAX', 'ZWU', 'BCCC.U'):
        x = by_t.get(t) or {}
        print('  ', t, '|', x.get('name'), '|', x.get('provider'), '|', x.get('category'), '|', x.get('strategy'), '|', x.get('currency'), x.get('distributionYield'), x.get('inception'), x.get('inceptionBefore'))
    for t in ('RSCL', 'ATDY'):
        if t in by_t: print(' ', t, [(d['exDate'], d['amount']) for d in by_t[t]['distributions'] if not d.get('projected')][:10], '| ref', [(d['exDate'], d['amount']) for d in (ref.get(t) or {}).get('distributions', []) if not d.get('projected')][:8])
    print('\nCOMPARISON (field: compared, agree, missing here)')
    for k, (n, ok, miss) in stats.items():
        print(f'  {k:11s} {n:4d} compared, {ok:4d} agree, {miss:4d} missing, {n - ok - miss:4d} differ')
    gaps = [f['_paygap'] for f in funds if f.get('_paygap') is not None]
    print(f'  pay dates: median |gap| {statistics.median(gaps) if gaps else "-"} days; exact {sum(1 for x in gaps if x == 0)}, within 3 days {sum(1 for x in gaps if x <= 3)} of {len(gaps)}')
    print(f'\nYahoo missing past payments the old record has: {len(holey)} funds:', ', '.join(holey))
    for k, v in bad.items():
        print(f'\n{k} differences ({len(v)}):'); [print('   ', x) for x in v[:40]]
