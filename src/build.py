"""Build dashboard.html = dashboard.src.html with the fund catalog embedded as `const DATA`.

Usage:  python3 build.py [catalog.json]
Default catalog: ../data/catalog.json (coveredcalldirectory.com export produced by catalog/convert.py).
The catalog is the list of ALL available funds; the user's holdings are chosen inside the dashboard.
"""
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
src_path = os.path.join(here, 'dashboard.src.html')
data_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, '..', 'data', 'catalog.json')
data = json.load(open(data_path))
assert isinstance(data.get('funds'), list) and data['funds'], 'catalog has no funds'
src = open(src_path).read()
assert src.count('/*__DATA__*/') == 1, 'data placeholder missing'
# compact JSON; escape "</" so no string can close the <script> tag
payload = json.dumps(data, separators=(',', ':'), ensure_ascii=False).replace('</', '<\\/')
out = src.replace('/*__DATA__*/', payload)
open(os.path.join(here, 'dashboard.html'), 'w', encoding='utf-8').write(out)
print(f"wrote dashboard.html: {len(out)/1024:.0f} KB, {len(data['funds'])} funds, as of {data.get('asOf')}")
