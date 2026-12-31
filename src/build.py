"""Build the dashboard: dashboard.src.html + the fund catalog -> ../app/dashboard.html and ../app/version.json.

The website's home page (../index.html) is a hand-written download page for the Microsoft Store app;
the dashboard itself lives at app/dashboard.html, which the desktop app (v1.0.4 and later) downloads.

Usage:  python3 build.py [catalog.json]
Default catalog: ../data/catalog.json (built from Yahoo Finance by funds.py).
The catalog is the list of ALL available funds; the user's holdings are chosen inside the dashboard.

Every build gets a build id (UTC time, e.g. 2026-11-29T18:05:00Z) written into the page's
<meta name="ccp-build"> and into app/version.json. The Windows desktop app reads app/version.json
on start-up and downloads app/dashboard.html when the website has a newer build.

../version.json (the root one) is only for desktop apps v1.0.3 and older, which read the root
version.json and index.html. It keeps their last build id, so they keep the dashboard they have
(index.html is now the download page and would fail their checks anyway), and its "app" field
tells installer copies a new version is out. Store copies get v1.0.4 from the Store.
"""
import datetime, hashlib, json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
root = os.path.join(here, '..')
src_path = os.path.join(here, 'dashboard.src.html')
data_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, 'data', 'catalog.json')
data = json.load(open(data_path, encoding='utf-8'))
assert isinstance(data.get('funds'), list) and data['funds'], 'catalog has no funds'
# funds added by hand (data/extra-funds.json), in case the catalog predates them
extra_path = os.path.join(root, 'data', 'extra-funds.json')
if os.path.exists(extra_path):
    have = {f['ticker'] for f in data['funds']}
    data['funds'] += [x['fund'] for x in json.load(open(extra_path, encoding='utf-8'))['funds'] if x['fund']['ticker'] not in have]
# Payouts a fund company has announced that Yahoo doesn't have yet (data/declared.json, kept by hand). Each one
# replaces the estimate for that ex-date, and later estimates repeat it (not for "oneOff": true). As soon as
# Yahoo reports a payment on that ex-date or a later one, Yahoo's figures are used and the entry does nothing.
# "currency": the currency the amount was declared in, when it differs from the fund's record (converted at
# the catalog's rate, as Yahoo does for those units).
def apply_declared(funds, entries, usd_cad=None):
    by = {f['ticker']: f for f in funds}
    day = datetime.date.fromisoformat
    per_year = {'Weekly': 52, 'Semi-Monthly': 24, 'Monthly': 12, 'Quarterly': 4, 'Semi-Annual': 2, 'Annual': 1}
    used = 0
    for e in sorted(entries, key=lambda e: e['exDate']):
        t, ex, amount = e['ticker'], day(e['exDate']), e['amount']
        f = by.get(t)
        if not f or not amount > 0 or e['payDate'] < e['exDate']:
            print(f"declared: {t} {e['exDate']} skipped (unknown ticker, or bad amount or dates)")
            continue
        dists = f.get('distributions') or []
        ccy = f.get('distCurrency') or f.get('currency')
        converted = e.get('currency', ccy) != ccy
        if converted:
            if not usd_cad or {e['currency'], ccy} != {'USD', 'CAD'}:
                print(f"declared: {t} {e['exDate']} skipped (no exchange rate for {e['currency']})")
                continue
            amount = round(amount * usd_cad if ccy == 'CAD' else amount / usd_cad, 6)
        near = 3 if f.get('frequency') == 'Weekly' else 6   # days: Yahoo's ex-date can differ a little
        have = [d for d in dists if not d.get('projected') and d.get('exDate') and (day(d['exDate']) - ex).days >= -near]
        if have:
            same = [d for d in have if abs((day(d['exDate']) - ex).days) <= near]
            if same and not any(abs(d['amount'] - amount) <= (0.03 * amount if converted else 0.0005) for d in same):
                print(f"declared: MISMATCH {t} {e['exDate']}: announced {amount}, Yahoo has {same[0]['amount']}")
            continue
        gap = 365 / per_year.get(f.get('frequency'), 12) / 2
        rest = [d for d in dists if not (d.get('projected') and abs((day(d['exDate']) - ex).days) <= gap)]
        if not e.get('oneOff'):
            rest = [dict(d, amount=amount) if d.get('projected') and d['exDate'] > e['exDate'] else d for d in rest]
            if f.get('latestDist') and f.get('distributionYield') is not None:
                f['distributionYield'] = round(f['distributionYield'] * amount / f['latestDist'], 2)
            f['latestDist'] = amount
        rest.append(dict(exDate=e['exDate'], payDate=e['payDate'], amount=amount, projected=False,
                         **({'special': True} if e.get('oneOff') else {})))
        f['distributions'] = sorted(rest, key=lambda d: d.get('exDate') or d['payDate'], reverse=True)
        used += 1
    return used
declared_path = os.path.join(root, 'data', 'declared.json')
if os.path.exists(declared_path):
    entries = json.load(open(declared_path, encoding='utf-8'))['declared']
    print(f"declared: {apply_declared(data['funds'], entries, (data.get('fx') or {}).get('usdCad'))} of {len(entries)} announced payouts applied")
src = open(src_path, encoding='utf-8').read()
assert src.count('/*__DATA__*/') == 1, 'data placeholder missing'
assert src.count('/*__BUILD__*/') == 1, 'build placeholder missing'
assert src.count('/*__TAX__*/') == 1, 'tax placeholder missing'
# official tax breakdowns (tax/scrape.py); an empty set if they haven't been collected
tax_path = os.path.join(root, 'data', 'tax.json')
tax = json.load(open(tax_path, encoding='utf-8')) if os.path.exists(tax_path) else {'funds': {}, 'missing': {}}
# official breakdowns the scraper doesn't collect (data/tax-extra.json, e.g. hand-added funds) win over a blank
extra_tax = os.path.join(root, 'data', 'tax-extra.json')
if os.path.exists(extra_tax):
    for t, v in json.load(open(extra_tax, encoding='utf-8'))['funds'].items():
        if v.get('year') == tax.get('year', v.get('year')) or t not in tax['funds']:
            tax['funds'][t] = v; tax.get('missing', {}).pop(t, None)
tax_payload = json.dumps(tax, separators=(',', ':'), ensure_ascii=False).replace('</', '<\\/')
build = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
# compact JSON; escape "</" so no string can close the <script> tag
payload = json.dumps(data, separators=(',', ':'), ensure_ascii=False).replace('</', '<\\/')
out = src.replace('/*__DATA__*/', payload).replace('/*__BUILD__*/', build).replace('/*__TAX__*/', tax_payload)
raw = out.encode('utf-8')
os.makedirs(os.path.join(root, 'app'), exist_ok=True)
open(os.path.join(root, 'app', 'dashboard.html'), 'wb').write(raw)
version = {'build': build, 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw), 'asOf': data.get('asOf')}
# optional: tell installed desktop apps about a newer installer
pkg = os.path.join(root, 'desktop', 'package.json')
if os.path.exists(pkg):
    version['app'] = json.load(open(pkg, encoding='utf-8'))['version']
    version['appUrl'] = 'https://apps.microsoft.com/detail/9MZWH4NM1393'  # Microsoft Store page
# the version the Microsoft Store has published: Store copies (v1.0.7+) offer an update on start-up when it's
# newer than theirs. Bump store/live-version.json only once Partner Center shows the new version live.
live = os.path.join(root, 'store', 'live-version.json')
if os.path.exists(live):
    version['storeApp'] = json.load(open(live, encoding='utf-8'))['version']
    version['app'] = version['storeApp']  # installer copies are sent to the Store page too, so only offer what it has
json.dump(version, open(os.path.join(root, 'app', 'version.json'), 'w', encoding='utf-8'), indent=2)
# for desktop apps v1.0.3 and older (see above): their last dashboard build, plus the newest app version
LEGACY_BUILD = '2026-12-03T04:25:23Z'
legacy = {'build': LEGACY_BUILD, 'note': 'For desktop app v1.0.3 and older. Newer apps read app/version.json.'}
if 'app' in version: legacy.update(app=version['app'], appUrl=version['appUrl'])
json.dump(legacy, open(os.path.join(root, 'version.json'), 'w', encoding='utf-8'), indent=2)
print(f"wrote app/dashboard.html: {len(raw)/1024:.0f} KB, {len(data['funds'])} funds, {len(tax['funds'])} official tax breakdowns, as of {data.get('asOf')}, build {build}")
