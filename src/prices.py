"""Refresh prices, 52-week ranges and the USD/CAD rate in ../data/catalog.json from Yahoo Finance.

Usage:  python3 prices.py      (then run build.py)
Also adds each fund's older distributions from Yahoo (distOlder: about 2 years back, before the catalog's own
record starts, e.g. for funds added by hand; the distribution calendar uses them). Also writes ../data/closes/<TICKER>.json (5 years of daily closes per fund, plus USDCAD.json), which the
holding editor reads to default a cost per share to the close on the purchase date the investor picks.
Run after each trading day's close (about 4:25 PM Toronto, with later retries) by .github/workflows/refresh-data.yml. Distributions, expense ratios and the rest
come from funds.py, which runs just before this.
A fund's distribution yield is rescaled to the new price (latest distribution x payments per year
over price). Nothing is written if fewer than 80% of prices came back.
"""
import datetime, glob, json, os, sys, time, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

here = os.path.dirname(os.path.abspath(__file__))
path = os.path.join(here, '..', 'data', 'catalog.json')
closes_dir = os.path.join(here, '..', 'data', 'closes')
cat = json.load(open(path, encoding='utf-8'))
UA = 'Mozilla/5.0 (compatible; covered-call-portfolio daily price refresh)'

def chart(sym, rng='5y'):
    url = 'https://query1.finance.yahoo.com/v8/finance/chart/' + urllib.parse.quote(sym) + '?range=' + rng + '&interval=1d&events=div'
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
_now = datetime.datetime.now(TZ)
TODAY_TO = _now.date().isoformat()
IN_SESSION = _now.weekday() < 5 and datetime.time(9, 30) <= _now.time() < datetime.time(16, 20)

def history(bars, ccy):
    """Daily closes, compact: days since `from` and the close on each (trading days only).
    Bars of (time, close, open, high, low) also give open/high/low (for the fund page's candlestick chart);
    a missing one is the close."""
    r4 = lambda v, c: round(v, 4) if isinstance(v, (int, float)) and v > 0 else c
    rows = [(day(b[0]), round(b[1], 4)) + tuple(r4(v, round(b[1], 4)) for v in b[2:5]) for b in bars if b[0] and b[1]]
    if not rows: return None
    d0 = datetime.date.fromisoformat(rows[0][0])
    seen, days, close, o, h, l = set(), [], [], [], [], []
    for r in rows:
        if r[0] in seen: continue
        seen.add(r[0]); days.append((datetime.date.fromisoformat(r[0]) - d0).days); close.append(r[1])
        if len(r) == 5: o.append(r[2]); h.append(max(r[3], r[1], r[2])); l.append(min(r[4], r[1], r[2]))
    out = {'ccy': ccy, 'from': rows[0][0], 'days': days, 'close': close}
    if len(o) == len(close): out.update(open=o, high=h, low=l)
    return out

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
    opens = q.get('open') or []
    bars = [(t, c, h, l, opens[i] if i < len(opens) else None) for i, (t, c, h, l) in enumerate(zip(ts, q.get('close') or [], q.get('high') or [], q.get('low') or []))]
    # Cboe Canada USD units (e.g. BCCC-U.NE): Yahoo gives the last trade in USD but the daily bars in CAD.
    # Spot that (bars ~ price x USD/CAD) and put the bars back in USD.
    # BCCC.U shows more: on a day with no USD trade, Yahoo's "last trade" is that CAD bar too (Dec 9 2026:
    # 8.27 CAD stored as USD while it traded near 5.75 USD); only a bar with volume (today's, while it trades)
    # is in USD. So for these (Yahoo says CAD for a USD fund) put every bar without volume, and a last trade
    # equal to such a bar, back in USD.
    vols = q.get('volume') or []
    scale = 1.0
    closes = [c for _, c, _, _, _ in bars if c]
    if f.get('currency') == 'USD' and str(m.get('currency', '')).upper() == 'CAD' and closes and FX:
        usd = [bool(i < len(vols) and vols[i]) for i in range(len(bars))]
        last = max(i for i, b in enumerate(bars) if b[1])
        if not usd[last] and abs(bars[last][1] / px - 1) < 0.02: px = px / FX
        bars = [b if usd[i] else (b[0], b[1] and b[1] / FX, b[2] and b[2] / FX, b[3] and b[3] / FX, b[4] and b[4] / FX) for i, b in enumerate(bars)]
    elif f.get('currency') == 'USD' and closes and FX and abs(closes[-1] / px / FX - 1) < 0.04 and abs(closes[-1] / px - 1) > 0.15:
        scale = 1 / FX
    bars = [(t, c and c * scale, h and h * scale, l and l * scale, o and o * scale) for t, c, h, l, o in bars]
    # GitHub sometimes starts the scheduled run hours late, even the next morning. While the market is open,
    # Yahoo's last trade is an intraday price, not a close: use the previous session's close instead,
    # and leave today's unfinished bar out (the desktop app shows live prices during the day).
    if IN_SESSION and bars and bars[-1][0] and day(bars[-1][0]) == TODAY_TO:
        bars = bars[:-1]
        done = [b for b in bars if b[1]]
        if not done: return f['ticker'], None
        px = done[-1][1]
        close_at = datetime.datetime.combine(datetime.date.fromisoformat(day(done[-1][0])), datetime.time(16, 0), TZ)
        m = dict(m, regularMarketTime=int(close_at.timestamp()))   # that session's 4 PM close
        ts = [b[0] for b in bars]
    # For some funds Yahoo's "last trade" sticks for days while its daily bars carry on (HURA, Dec 2026:
    # stuck at Nov 30 though it traded on Dec 11): use the newest day that actually traded.
    traded = [b for i, b in enumerate(bars) if b[0] and b[1] and i < len(vols) and vols[i]]
    if traded and m.get('regularMarketTime') and day(traded[-1][0]) > day(m['regularMarketTime']):
        px = traded[-1][1]
        close_at = datetime.datetime.combine(datetime.date.fromisoformat(day(traded[-1][0])), datetime.time(16, 0), TZ)
        m = dict(m, regularMarketTime=int(close_at.timestamp()))
    hist = history([(t, c, o, h, l) for t, c, h, l, o in bars], 'USD' if f.get('currency') == 'USD' else 'CAD')
    # the 52-week range uses the last year of the 5-year history
    if ts: bars = [b for b in bars if b[0] and b[0] >= ts[-1] - 365 * 86400]
    traded_last = bool(bars) and bool(bars[-1][1])
    earlier = [c for _, c, _, _, _ in bars[:-1] if c]
    prev = (earlier[-1] if earlier else None) if traded_last else px
    highs = [h for _, _, h, _, _ in bars if h]; lows = [l for _, _, _, l, _ in bars if l]
    when = m.get('regularMarketTime')
    return f['ticker'], dict(price=round(px, 4),
        prevClose=round(prev, 4) if prev else m.get('chartPreviousClose'),
        wkHigh=round(max(highs + [px]), 4) if highs else m.get('fiftyTwoWeekHigh'),
        wkLow=round(min(lows + [px]), 4) if lows else m.get('fiftyTwoWeekLow'),
        priceDate=day(when) if when else None,
        time=when, session=ts[-1] if ts else None, hist=hist, older=older_dists(f, res))

def older_dists(f, res):
    """Distributions from before the catalog's record starts, back to about 26 months ago, from Yahoo's dividend
    events (ex-dates and amounts). Yahoo has no pay dates: each is the ex-date plus the fund's usual gap between
    ex-date and pay date in the catalog's record (payEst). Amounts are put on the record's footing by the
    median ratio over the ex-dates both sources have (this also covers units Yahoo reports in the other currency);
    a fund whose overlap doesn't agree gets none."""
    ev = ((res.get('events') or {}).get('dividends') or {}).values()
    yh = sorted((day(v['date']), v['amount']) for v in ev if v.get('date') and isinstance(v.get('amount'), (int, float)) and v['amount'] > 0)
    rec = [d for d in f.get('distributions') or [] if not d.get('projected') and d.get('exDate') and d.get('amount')]
    if not yh or len(rec) < 2: return []
    def near(a, b): return abs((datetime.date.fromisoformat(a) - datetime.date.fromisoformat(b)).days) <= 3
    ratios = sorted(d['amount'] / a for d in rec for x, a in yh if near(d['exDate'], x))
    if len(ratios) < 2: return []
    r = ratios[len(ratios) // 2]
    if not 0.55 < r < 1.8 or sum(abs(q / r - 1) < 0.03 for q in ratios) < 0.6 * len(ratios): return []
    gaps = sorted((datetime.date.fromisoformat(d['payDate']) - datetime.date.fromisoformat(d['exDate'])).days
                  for d in rec if d.get('payDate') and d['payDate'] >= d['exDate'])
    gap = gaps[len(gaps) // 2] if gaps else 7
    first = min(d['exDate'] for d in rec)
    since = (datetime.date.fromisoformat(TODAY_TO) - datetime.timedelta(days=800)).isoformat()
    out = []
    for x, a in yh:
        if since <= x and x < first and not near(x, first):
            out.append({'exDate': x, 'payDate': (datetime.date.fromisoformat(x) + datetime.timedelta(days=gap)).isoformat(),
                        'amount': round(a * r, 6), 'payEst': True})
    return out[::-1]

fx = chart('USDCAD=X')
FX = fx.get('meta', {}).get('regularMarketPrice') if fx else None
fx_hist = None
if fx:
    q = (fx.get('indicators', {}).get('quote') or [{}])[0]
    fx_hist = history(list(zip(fx.get('timestamp') or [], q.get('close') or [])), 'CAD')

funds = cat['funds']
with ThreadPoolExecutor(max_workers=4) as ex:
    got = dict(ex.map(quote, funds))
ok = {t: v for t, v in got.items() if v}
print(f'{len(ok)} of {len(funds)} prices received; older distributions for {sum(1 for v in ok.values() if v.get("older"))} funds')
if len(ok) < 0.8 * len(funds):
    sys.exit('too few prices came back: catalog left unchanged')

latest = session = 0
for f in funds:
    v = ok.get(f['ticker'])
    if not v: continue
    old = f.get('price')
    if old and f.get('currency') == 'USD' and FX and abs(old / v['price'] / FX - 1) < 0.04:
        old = old / FX   # an older catalog listed some USD units (Cboe Canada .U) at a CAD price
    if old and f.get('distributionYield') is not None:
        f['distributionYield'] = round(f['distributionYield'] * old / v['price'], 2)
    if v.get('older'): f['distOlder'] = v['older']
    else: f.pop('distOlder', None)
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

# daily close history, one small file per fund (fetched only when an investor picks a purchase date)
os.makedirs(closes_dir, exist_ok=True)
def save(name, h):
    json.dump(h, open(os.path.join(closes_dir, name + '.json'), 'w', encoding='utf-8'), separators=(',', ':'))

def rows_of(h):
    """{iso day: (close, open, high, low)} from a saved history (open/high/low = close where it has none)."""
    d0 = datetime.date.fromisoformat(h['from']); c = h['close']; ohl = len(h.get('open') or []) == len(c)
    return {(d0 + datetime.timedelta(days=x)).isoformat(): (c[i], h['open'][i] if ohl else c[i], h['high'][i] if ohl else c[i], h['low'][i] if ohl else c[i])
            for i, x in enumerate(h['days'])}

def merged(name, h):
    """Yahoo keeps only a few weeks of prices for some listings (Cboe Canada CDRs such as NVDA, new units such as
    SPAY.U): keep the days saved on earlier nights that Yahoo no longer returns, so their charts grow day by day.
    A single day far from both neighbours that agree with each other is a bad print (BLOV, Oct 12 2023): left out."""
    try: old = json.load(open(os.path.join(closes_dir, name + '.json'), encoding='utf-8'))
    except Exception: old = None
    # only for short histories: a long one is Yahoo's own (split-adjusted) record, kept as Yahoo gives it
    rows = rows_of(old) if old and old.get('ccy') == h.get('ccy') and len(h['close']) < 250 else {}
    rows = {d: r for d, r in rows.items() if d < h['from']}
    rows.update(rows_of(h))
    days = sorted(rows)
    keep = [d for i, d in enumerate(days) if not (0 < i < len(days) - 1 and
            abs(rows[days[i+1]][0] / rows[days[i-1]][0] - 1) < 0.05 and abs(rows[d][0] / rows[days[i-1]][0] - 1) > 0.2)]
    d0 = datetime.date.fromisoformat(keep[0])
    return {'ccy': h['ccy'], 'from': keep[0], 'days': [(datetime.date.fromisoformat(d) - d0).days for d in keep],
            'close': [rows[d][0] for d in keep], 'open': [rows[d][1] for d in keep], 'high': [rows[d][2] for d in keep], 'low': [rows[d][3] for d in keep]}

n = 0
for t, v in ok.items():
    if v.get('hist'): save(t, merged(t, v['hist'])); n += 1
if fx_hist: save('USDCAD', fx_hist)
print(f'close history saved for {n} funds' + (' and USD/CAD' if fx_hist else ''))
print(f"prices as of {cat['updated']} ({cat['asOf']}), USD/CAD {cat['fx'].get('usdCad')}")
