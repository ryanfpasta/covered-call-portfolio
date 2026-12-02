"""Build the site: dashboard.src.html + the fund catalog -> ../index.html and ../version.json.

Usage:  python3 build.py [catalog.json]
Default catalog: ../data/catalog.json (coveredcalldirectory.com export produced by convert.py).
The catalog is the list of ALL available funds; the user's holdings are chosen inside the dashboard.

Every build gets a build id (UTC time, e.g. 2026-11-29T18:05:00Z) written into the page's
<meta name="ccp-build"> and into version.json. The Windows desktop app reads version.json
on start-up and downloads index.html when the website has a newer build.
"""
import datetime, hashlib, json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
root = os.path.join(here, '..')
src_path = os.path.join(here, 'dashboard.src.html')
data_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, 'data', 'catalog.json')
data = json.load(open(data_path, encoding='utf-8'))
assert isinstance(data.get('funds'), list) and data['funds'], 'catalog has no funds'
# funds the directory doesn't list (data/extra-funds.json), in case the catalog predates them
extra_path = os.path.join(root, 'data', 'extra-funds.json')
if os.path.exists(extra_path):
    have = {f['ticker'] for f in data['funds']}
    data['funds'] += [x['fund'] for x in json.load(open(extra_path, encoding='utf-8'))['funds'] if x['fund']['ticker'] not in have]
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
open(os.path.join(root, 'index.html'), 'wb').write(raw)
version = {'build': build, 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw), 'asOf': data.get('asOf')}
# optional: tell installed desktop apps about a newer installer
pkg = os.path.join(root, 'desktop', 'package.json')
if os.path.exists(pkg):
    version['app'] = json.load(open(pkg, encoding='utf-8'))['version']
    version['appUrl'] = 'https://github.com/ryanfpasta/covered-call-portfolio/releases/latest'
json.dump(version, open(os.path.join(root, 'version.json'), 'w', encoding='utf-8'), indent=2)
print(f"wrote index.html: {len(raw)/1024:.0f} KB, {len(data['funds'])} funds, {len(tax['funds'])} official tax breakdowns, as of {data.get('asOf')}, build {build}")
