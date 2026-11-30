"""Official tax breakdown sources, one entry per fund provider.

Each provider has
  fetch(year, ctx) -> list of (doc_name, bytes, source_url)   downloads the official document(s)
  parse(year, docs) -> list of records                         reads them back from tax/docs/<year>/

A record is one fund ticker's annual tax breakdown, as PUBLISHED, per unit:
  {ticker, perUnit:{elig, nonElig, cdnDiv, other, capGain, roc, foreign, foreignTax, total, cash?, notional?},
   pct?: {...}  (only when the document itself states percentages), source, docTitle}
`foreignTax` is the foreign tax withheld/paid, stored as a positive number. Every published component adds up
to `total` as   elig + nonElig + cdnDiv + other + capGain + roc + foreign - foreignTax.
Nothing is estimated: a figure that is not in the document is 0 only when the document shows it as zero or a
dash; a fund that is not in the document is simply absent. scrape.py checks the arithmetic of every record and
drops any that doesn't add up.

Fetching runs on GitHub Actions (see .github/workflows/tax-breakdowns.yml). Where a provider moves its document
every year the fetcher finds this year's link on the provider's tax page by its link text, so no URL needs
editing; DOC_OVERRIDES in scrape.py can pin a URL if a site changes.
"""
import io, json, re, html as htmllib

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/126.0 Safari/537.36")

KEYS = ["elig", "nonElig", "cdnDiv", "other", "capGain", "roc", "foreign", "foreignTax"]


# ---------------------------------------------------------------- helpers
def num(s):
    """'0.12345', '-', '—', '$-', '(0.01)', '-$0.05', '1,234.5', '12.5%'  ->  float (dash = 0)."""
    if s is None:
        return 0.0
    if isinstance(s, (int, float)):
        return float(s)
    t = str(s).strip().replace(",", "").replace("$", "").replace("%", "").replace("−", "-")
    if t in ("", "-", "—", "–", "*", "n/a", "N/A"):
        return 0.0
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    v = float(t)
    return -v if neg else v


def is_num(s):
    t = str(s).strip().replace(",", "").replace("$", "").replace("−", "-")
    return bool(re.fullmatch(r"\(?-?\d*\.?\d+\)?%?|-|—|–", t)) and t not in ("",)


def decimals(s):
    m = re.search(r"\.(\d+)", str(s))
    return len(m.group(1)) if m else 0


def rec(ticker, per, source, title, pct=None, places=None, note=None):
    out = {"ticker": ticker.upper(), "perUnit": {k: 0.0 for k in KEYS}, "source": source, "docTitle": title}
    for k, v in per.items():
        out["perUnit"][k] = round(float(v), 8)
    out["perUnit"]["foreignTax"] = abs(out["perUnit"]["foreignTax"])
    if pct:
        out["pct"] = {k: round(float(v), 6) for k, v in pct.items()}
        out["pct"]["foreignTax"] = abs(out["pct"].get("foreignTax", 0.0))
    if places is not None:
        out["places"] = places
    if note:
        out["note"] = note
    return out


def pdf_lines(data):
    """Text lines of a PDF, words in reading order, with x positions: [(page, top, [words])]."""
    import pdfplumber
    out = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for pi, p in enumerate(pdf.pages):
            rows = {}
            for w in p.extract_words(keep_blank_chars=False, use_text_flow=False):
                key = round(w["top"] / 2.5)
                rows.setdefault(key, []).append(w)
            for t in sorted(rows):
                ws = sorted(rows[t], key=lambda w: w["x0"])
                # join "(" + "0.01)" that pdfplumber splits
                merged = []
                for w in ws:
                    if merged and merged[-1]["text"] in ("(", "-", "$", "-$") and w["x0"] - merged[-1]["x1"] < 4:
                        m = dict(merged[-1]); m["text"] = m["text"] + w["text"]; m["x1"] = w["x1"]; merged[-1] = m
                    else:
                        merged.append(dict(w))
                out.append((pi, t, merged))
    return out


def get(ctx, url, **kw):
    r = ctx.session.get(url, timeout=60, **kw)
    r.raise_for_status()
    return r


def find_link(ctx, page_url, pattern, year):
    """On a provider's tax page, the href of the first link whose text matches pattern (with {year})."""
    h = get(ctx, page_url).text
    rx = re.compile(pattern.format(year=year), re.I)
    for m in re.finditer(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', h, re.I | re.S):
        text = re.sub(r"<[^>]+>", " ", m.group(2))
        text = re.sub(r"\s+", " ", htmllib.unescape(text)).strip()
        if rx.search(text) or rx.search(m.group(1)):
            href = htmllib.unescape(m.group(1))
            if href.startswith("/"):
                from urllib.parse import urljoin
                href = urljoin(page_url, href)
            return href
    raise RuntimeError(f"no link matching {pattern!r} on {page_url}")


# ---------------------------------------------------------------- Hamilton (HTML table on the tax page)
HAMILTON_PAGE = "https://hamiltonetfs.com/tax-information/"


def hamilton_fetch(year, ctx):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(get(ctx, HAMILTON_PAGE).text, "html.parser")
    tables = []
    for t in soup.find_all("table"):
        yr = None
        el = t
        while el is not None and yr is None:
            prev = el.find_previous(string=re.compile(r"^\s*20\d\d\s*$"))
            if prev:
                yr = prev.strip()
            el = None
        rows = [[c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])] for tr in t.find_all("tr")]
        tables.append({"year": yr, "rows": rows})
    return [("hamilton.json", json.dumps({"url": HAMILTON_PAGE, "tables": tables}, indent=1).encode(), HAMILTON_PAGE)]


def hamilton_parse(year, docs):
    d = json.loads(docs["hamilton.json"])
    src = d.get("url", HAMILTON_PAGE)
    tbl = next((t for t in d["tables"] if str(t.get("year")) == str(year)), None)
    if not tbl:
        return []
    hdr = [h.upper() for h in tbl["rows"][0]]
    col = {}
    for i, h in enumerate(hdr):
        if h.startswith("TICKER"): col["ticker"] = i
        elif "ELIGIBLE" in h: col["elig"] = i
        elif "CAPITAL GAIN" in h: col["capGain"] = i
        elif "OTHER INCOME" in h: col["other"] = i
        elif "FOREIGN INCOME" in h: col["foreign"] = i
        elif "FOREIGN TAX" in h: col["foreignTax"] = i
        elif "RETURN OF CAPITAL" in h: col["roc"] = i
        elif h.startswith("TOTAL"): col["total"] = i
    need = {"ticker", "elig", "capGain", "other", "foreign", "foreignTax", "roc", "total"}
    assert need <= set(col), f"Hamilton {year} table columns changed: {hdr}"
    out = []
    for r in tbl["rows"][1:]:
        if len(r) < len(hdr) or not r[col["ticker"]]:
            continue
        per = {k: num(r[i]) for k, i in col.items() if k != "ticker"}
        places = max(decimals(r[i]) for k, i in col.items() if k != "ticker")
        out.append(rec(r[col["ticker"]], per, src, f"Hamilton ETFs – Tax Information, {year} T3 factors per unit", places=places))
    return out


# ---------------------------------------------------------------- Harvest (two PDFs: Harvest ETFs, High Income Shares)
HARVEST_PAGES = [("harvest.pdf", "https://harvestportfolios.com/tax-information/"),
                 ("harvest-high-income-shares.pdf", "https://harvestportfolios.com/high-income-shares/tax-information/")]


def harvest_fetch(year, ctx):
    out = []
    for name, page in HARVEST_PAGES:
        url = find_link(ctx, page, r"Tax Summary \({year}\)", year)
        out.append((name, get(ctx, url).content, url))
    return out


HARVEST_COLS = ["elig", "other", "foreign", "foreignTax", "roc", "capGain", "total"]


def _check_harvest_header(words):
    """Column order on the header lines must be Eligible, Other, Foreign, Withholding, ROC, Capital, Total."""
    xs = {}
    for w in words:
        t = w["text"]
        if t in ("Eligible", "Other", "Foreign", "Withholding", "ROC", "Capital", "Total") and t not in xs:
            xs[t] = (w["x0"] + w["x1"]) / 2
    return xs


def harvest_parse(year, docs, sources):
    out = []
    for name, _ in HARVEST_PAGES:
        if name not in docs:
            continue
        lines = pdf_lines(docs[name])
        # header x positions (3 header lines are close together): collect per page
        hdr = {}
        for pi, top, ws in lines:
            for t, x in _check_harvest_header(ws).items():
                hdr.setdefault(pi, {}).setdefault(t, x)
        order_ok = {}
        for pi, h in hdr.items():
            seq = [k for k, _ in sorted(h.items(), key=lambda kv: kv[1]) if k != "Eligible" or True]
            want = ["Eligible", "Other", "Foreign", "Withholding", "ROC", "Capital", "Total"]
            order_ok[pi] = [k for k in seq if k in want] == [k for k in want if k in h]
        pending = {}
        for pi, top, ws in lines:
            toks = [w["text"] for w in ws]
            # find "<TICKER> v1..v7" at the end of the line (per-record-date corp-class tables have dates in them)
            if len(toks) < 8 or any(re.search(r"\d{1,2}-[A-Z][a-z]{2}-\d\d", t) for t in toks):
                continue
            vals, tk = toks[-7:], toks[-8]
            if not all(is_num(v) for v in vals) or not re.fullmatch(r"[A-Z][A-Z0-9]{1,6}(\.[A-Z])?", tk):
                continue
            if not order_ok.get(pi, False):
                raise AssertionError(f"Harvest {name} page {pi+1}: column order changed")
            if all(v.endswith("%") for v in vals):
                pending[tk] = {k: num(v) for k, v in zip(HARVEST_COLS, vals)}
            elif tk in pending:
                pct = pending.pop(tk)
                per = {k: num(v) for k, v in zip(HARVEST_COLS, vals)}
                places = max(decimals(v) for v in vals)
                p = {k: v for k, v in pct.items() if k != "total"}
                p["total"] = pct["total"]
                out.append(rec(tk, per, sources.get(name), f"Harvest ETFs – {year} Annual Distributions (Tax Summary)",
                               pct=p, places=places,
                               note="Per-unit amounts are published rounded to the cent; the percentages are the exact split."))
        out += _harvest_corp_classes(year, lines, sources.get(name), name)
    return out


def _harvest_corp_classes(year, lines, src, name):
    """Harvest's corporate-class ETFs are listed per distribution: % split, then per-unit amounts, per record date.
    The year = the distributions PAID in the year (corporate dividends are taxed when paid). Each part is
    Harvest's percentage x the declared distribution; the parts are then added up over the year."""
    start = next((i for i, (pi, top, ws) in enumerate(lines) if "corporate classes" in " ".join(w["text"] for w in ws)), None)
    if start is None:
        return []
    cols = {}
    for pi, top, ws in lines[start:]:
        for w in ws:
            if w["text"] in ("Eligible", "Other", "Foreign", "Withholding", "ROC", "Capital", "Total", "Ticker") and w["text"] not in cols:
                cols[w["text"]] = (w["x0"] + w["x1"]) / 2
    keys = [("Eligible", "elig"), ("Other", "other"), ("Foreign", "foreign"), ("Withholding", "foreignTax"), ("ROC", "roc"), ("Capital", "capGain"), ("Total", "total")]
    if len(cols) < 8 or [cols[k] for k, _ in keys] != sorted(cols[k] for k, _ in keys):
        raise AssertionError("Harvest corporate classes: header not recognised")
    def col_of(w):
        cx = (w["x0"] + w["x1"]) / 2
        k = min(keys, key=lambda kv: abs(cols[kv[0]] - cx))
        if abs(cols[k[0]] - cx) > 30:
            raise AssertionError(f"Harvest corporate classes: {w['text']} not under a column")
        return k[1]
    blocks, cur, tickers = [], None, []
    for pi, top, ws in lines[start:]:
        nums = [w for w in ws if is_num(w["text"]) and (w["x0"] + w["x1"]) / 2 > cols["Ticker"] + 80]
        dates = [w["text"] for w in ws if re.fullmatch(r"\d{1,2}-[A-Z][a-z]{2}-\d\d", w["text"])]
        tk = [w["text"] for w in ws if abs((w["x0"] + w["x1"]) / 2 - cols["Ticker"]) < 25 and re.fullmatch(r"[A-Z]{3,6}", w["text"])]
        if tk:
            tickers.append((pi, top, tk[0]))
        if nums and all(w["text"].endswith("%") for w in nums):
            cur = {"pos": (pi, top), "pct": {col_of(w): num(w["text"]) for w in nums}}
            blocks.append(cur)
        elif dates and cur is not None:
            cur["dates"] = dates; cur["pos"] = (pi, top)
        elif nums and cur is not None and "amt" not in cur:
            cur["amt"] = {col_of(w): num(w["text"]) for w in nums}
    out = []
    if not tickers:
        return out
    groups = {}
    for b in blocks:
        if "dates" not in b or "amt" not in b:
            raise AssertionError("Harvest corporate classes: incomplete distribution row")
        # the ticker is printed beside one of the fund's record dates: take the closest one
        t = min(tickers, key=lambda t: (abs(t[0] - b["pos"][0]) * 10000 + abs(t[1] - b["pos"][1])))
        groups.setdefault(t[2], []).append(b)
    for tk, bs in groups.items():
        paid = [b["dates"][1] for b in bs]
        if len(set(paid)) != len(paid):
            raise AssertionError(f"Harvest corporate classes: {tk} has a repeated payment date")
        per = {k: 0.0 for _, k in keys}
        bad = None
        for b in bs:
            if not b["dates"][1].endswith(str(year)[2:]):
                continue
            p, a = b["pct"], b["amt"]
            tot = a.get("total", 0)
            if abs(sum(v for k, v in p.items() if k not in ("total", "foreignTax")) - p.get("foreignTax", 0) - 100) > 0.05:
                bad = f"the {b['dates'][0]} percentages don't add to 100%"
            for k, v in p.items():
                if k != "total":
                    per[k] += v / 100 * tot
            per["total"] += tot
        r = rec(tk, per, src, f"Harvest High Income Shares – {year} distributions of the corporate classes (per record date)",
                places=4, note=f"Harvest lists these corporate-class distributions one by one; the year adds up the {len(bs)} distributions paid in {year}, each split by Harvest's published percentages.")
        if bad:
            r["invalid"] = bad
        out.append(r)
    return out


# ---------------------------------------------------------------- Global X (PDF, per unit)
GLOBALX_PAGE = "https://www.globalx.ca/tax-information"
GLOBALX_COLS = ["other", "foreign", "foreignTax", "elig", "capGain", "roc", "total"]


def globalx_fetch(year, ctx):
    try:
        url = find_link(ctx, GLOBALX_PAGE, r"{year}.*(Distribution|T3)", year)
    except Exception:
        url = ctx.override("globalx") or f"https://www.globalx.ca/wp-content/uploads/{year+1}/03/{year}_Distributions_ENG.pdf"
    return [("globalx.pdf", get(ctx, url).content, url)]


def globalx_parse(year, docs, sources):
    lines = pdf_lines(docs["globalx.pdf"])
    out, seen_hdr = [], set()
    for pi, top, ws in lines:
        toks = [w["text"] for w in ws]
        line = " ".join(toks)
        if line.startswith("Ticker") and "Other" in line:
            want = ["Other", "Foreign", "Foreign", "Eligible", "Capital", "Return", "Total"]
            got = [t for t in toks if t in want]
            if got[:7] != want:
                raise AssertionError(f"Global X page {pi+1}: column order changed: {line}")
            seen_hdr.add(pi)
        if len(toks) != 8:
            continue
        tk = re.sub(r"[¹²³⁴⁵⁶⁷⁸⁹⁰*]+$", "", toks[0])
        vals = toks[1:]
        if not re.fullmatch(r"[A-Z][A-Z0-9]{1,6}(\.[A-Z])?", tk) or not all(is_num(v) for v in vals):
            continue
        if pi not in seen_hdr and (pi - 1) not in seen_hdr:
            raise AssertionError(f"Global X page {pi+1}: data row without a recognised header")
        per = {k: num(v) for k, v in zip(GLOBALX_COLS, vals)}
        out.append(rec(tk, per, sources.get("globalx.pdf"), f"Global X – {year} Distribution and T3 Tax Factors Summary",
                       places=max(decimals(v) for v in vals)))
    return out


# ---------------------------------------------------------------- Evolve (PDF, per unit, notional shown)
EVOLVE_PAGE = "https://evolveetfs.com/tax-information/"
EVOLVE_COLS = ["cash", "notional", "total", "roc", "capGain", "elig", "nonElig", "other", "foreign", "foreignTax"]


def evolve_fetch(year, ctx):
    try:
        url = find_link(ctx, EVOLVE_PAGE, r"TaxFactorBreakdown-{year}|Tax Factor.*{year}", year)
    except Exception:
        url = ctx.override("evolve") or f"https://evolveetfs.com/wp-content/uploads/{year+1}/03/EvolveTaxFactorBreakdown-{year}.pdf"
    return [("evolve.pdf", get(ctx, url).content, url)]


def evolve_parse(year, docs, sources):
    import pdfplumber
    lines = pdf_lines(docs["evolve.pdf"])
    money = r"(?:-?\$-|-?\$\d[\d,]*\.\d+)"
    # column centres from the header words on each page, then every value line must line up with them
    want = ["Cash", "Notional", "Total", "ROC", "Capital", "Eligible", "Non", "Other", "Foreign", "Withholding"]
    centres = {}
    for pi, top, ws in lines:
        for w in ws:
            if w["text"] in want and top < 60:
                centres.setdefault(pi, {}).setdefault(w["text"], []).append((w["x0"] + w["x1"]) / 2)
    value_lines = []
    for pi, top, ws in lines:
        vals = [w for w in ws if re.fullmatch(money, w["text"])]
        if not vals:
            continue
        if len(vals) != 10:
            raise AssertionError(f"Evolve page {pi+1}: a row has {len(vals)} amounts, expected 10")
        c = centres.get(pi, {})
        try:
            xs = [min(c["Cash"]), min(c["Notional"]), min(x for x in c["Total"] if x > min(c["Notional"])), min(c["ROC"]),
                  min(c["Capital"]), min(c["Eligible"]), min(c["Non"]), min(c["Other"]), min(c["Foreign"]), min(c["Withholding"])]
        except (KeyError, ValueError):
            raise AssertionError(f"Evolve page {pi+1}: header not recognised")
        if xs != sorted(xs):
            raise AssertionError(f"Evolve page {pi+1}: column order changed")
        for i, w in enumerate(vals):
            cx = (w["x0"] + w["x1"]) / 2
            if min(range(10), key=lambda j: abs(xs[j] - cx)) != i:
                raise AssertionError(f"Evolve page {pi+1}: amount {w['text']} is not under column {want[i]}")
        value_lines.append([w["text"] for w in vals])
    out = []
    # pair each amounts row with the ticker printed above it in the "Bloomberg Ticker" column
    tickers, last = [], None
    for pi, top, ws in lines:
        tcol = min(centres.get(pi, {}).get("Cash", [173])) - 55  # the ticker column sits left of "Cash"
        for w in ws:
            cx = (w["x0"] + w["x1"]) / 2
            if abs(cx - tcol) < 30 and re.fullmatch(r"[A-Z]{2,6}(/[A-Z])?", w["text"]) and w["text"] not in ("CN",):
                last = w["text"]
        vals = [w["text"] for w in ws if re.fullmatch(money, w["text"])]
        if vals:
            if not last:
                raise AssertionError(f"Evolve page {pi+1}: amounts without a ticker")
            tickers.append((last.replace("/", "."), vals)); last = None
    if len(tickers) != len(value_lines):
        raise AssertionError(f"Evolve: {len(tickers)} tickers but {len(value_lines)} value rows")
    for tk, vals in tickers:
        per = {k: num(v.replace("$-", "-")) for k, v in zip(EVOLVE_COLS, vals)}
        out.append(rec(tk, per, sources.get("evolve.pdf"), f"Evolve ETFs – Distributions Tax Factor Breakdown {year}",
                       places=max(decimals(v) for v in vals)))
    return out


# ---------------------------------------------------------------- Ninepoint (PDF, T3 + T5 summaries, sparse columns)
NINEPOINT_PAGE = "https://www.ninepoint.com/distributions-tax/"
NINEPOINT_COLS = ["total", "other", "foreign", "foreignTax", "cdnDiv", "roc", "capGain"]


def ninepoint_fetch(year, ctx):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(get(ctx, NINEPOINT_PAGE).text, "html.parser")
    for a in soup.find_all("a", href=True):
        if a.get_text(strip=True) == "Distribution Tax Factors" and f"{year}-distribution-summary" in a["href"]:
            url = a["href"] if a["href"].startswith("http") else "https://www.ninepoint.com" + a["href"]
            return [("ninepoint.pdf", get(ctx, url).content, url)]
    raise RuntimeError("Ninepoint: no Distribution Tax Factors link for %s" % year)


def ninepoint_parse(year, docs, sources):
    lines = pdf_lines(docs["ninepoint.pdf"])
    out = []
    cols = {}  # page -> list of ($ x-centre) for the 7 columns, % x-centres
    labels_ok = {}
    for pi, top, ws in lines:
        toks = [w["text"] for w in ws]
        if toks and all(t in ("$", "%") for t in toks) and toks.count("$") == 7:
            cols[pi] = ([(w["x0"] + w["x1"]) / 2 for w in ws if w["text"] == "$"],
                        [(w["x0"] + w["x1"]) / 2 for w in ws if w["text"] == "%"])
        if "OTHER" in toks and "CANADIAN" in toks:
            seq = [t for t in toks if t in ("OTHER", "FOREIGN", "CANADIAN", "RETURN", "CAPITAL")]
            labels_ok[pi] = seq == ["OTHER", "FOREIGN", "FOREIGN", "CANADIAN", "RETURN", "CAPITAL"]
    for pi, top, ws in lines:
        toks = [w["text"] for w in ws]
        line = " ".join(toks)
        m = re.search(r"\(([A-Z]{2,6}(?:\.[A-Z]+)?)\)", line)
        tk = m.group(1) if m else (toks[0] if toks and re.fullmatch(r"[A-Z]{3,6}", toks[0]) else None)
        if not tk or pi not in cols:
            continue
        nums = [w for w in ws if is_num(w["text"])]
        if not nums:
            continue
        if labels_ok.get(pi) is False:
            raise AssertionError(f"Ninepoint page {pi+1}: column labels changed")
        dollar_x, pct_x = cols[pi]
        per, pct = {}, {}
        ok = True
        for w in nums:
            c = (w["x0"] + w["x1"]) / 2
            if w["text"].endswith("%"):
                j = min(range(len(pct_x)), key=lambda i: abs(pct_x[i] - c))
                pct[NINEPOINT_COLS[j + 1]] = num(w["text"])
            else:
                j = min(range(len(dollar_x)), key=lambda i: abs(dollar_x[i] - c))
                if abs(dollar_x[j] - c) > 40 or NINEPOINT_COLS[j] in per:
                    ok = False
                per[NINEPOINT_COLS[j]] = num(w["text"])
        if not ok or "total" not in per:
            continue
        out.append(rec(tk, per, sources.get("ninepoint.pdf"), f"Ninepoint – {year} Distribution Summary (T3/T5 factors)",
                       places=6))
    return out


# ---------------------------------------------------------------- BMO (JavaScript table: needs a real browser)
BMO_PAGE = "https://bmogam.com/ca-en/products/exchange-traded-funds/find-an-etf/?tab=distribution"
BMO_JS = r"""
async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const rows = {}; let hdr = null;
  const grab = () => { const t = document.querySelector('table'); hdr = [...t.rows[0].cells].map(c => c.innerText.trim());
    for (const r of [...t.rows].slice(1)) { const c = [...r.cells].map(x => x.innerText.trim()); rows[c[1] + '|' + c[0]] = c; } };
  grab();
  const nextBtn = () => [...document.querySelectorAll('*')].filter(b => b.childElementCount <= 2 && b.innerText && b.innerText.trim() === 'Next').pop();
  for (let n = 0; n < 60; n++) {
    const b = nextBtn(); if (!b || b.getAttribute('aria-disabled') === 'true' || /disabled/.test(b.className)) break;
    const before = document.querySelector('table').rows[1].innerText; b.click();
    let k = 0; while (k < 60 && document.querySelector('table').rows[1].innerText === before) { await sleep(150); k++; }
    if (k >= 60) break; grab();
  }
  const tab = [...document.querySelectorAll('[role=tab]')].find(t => /Distribution Tax/.test(t.innerText));
  return {tab: tab ? tab.innerText.trim() : null, hdr: hdr.slice(0, 10), rows: Object.values(rows).map(r => [r[0].replace(/\s+/g, ' '), ...r.slice(1, 10)])};
}
"""


def bmo_fetch(year, ctx):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(user_agent=UA)
        pg.goto(BMO_PAGE, wait_until="networkidle", timeout=120000)
        tab = pg.get_by_role("tab", name=re.compile(rf"{year} Distribution Tax"))
        tab.click()
        pg.wait_for_timeout(4000)
        data = pg.evaluate(BMO_JS)
        b.close()
    if not data.get("tab") or str(year) not in data["tab"]:
        raise RuntimeError(f"BMO: the {year} Distribution Tax tab is not published yet ({data.get('tab')})")
    return [("bmo.json", json.dumps({"url": BMO_PAGE, "tab": data["tab"], "data": {"hdr": data["hdr"], "rows": data["rows"]}}, indent=1).encode(), BMO_PAGE)]


def bmo_parse(year, docs, sources):
    d = json.loads(docs["bmo.json"])
    if str(year) not in (d.get("tab") or ""):
        return []
    hdr = [h.lower() for h in d["data"]["hdr"]]
    m = {"eligible dividend": "elig", "non-eligible dividend": "nonElig", "other income": "other", "capital gains": "capGain",
         "return of capital": "roc", "foreign income": "foreign", "foreign tax paid": "foreignTax"}
    col = {}
    for i, h in enumerate(hdr):
        for k, v in m.items():
            if h == k:
                col[v] = i
        if h.startswith("total distribution"):
            col["total"] = i
        if h == "ticker":
            col["ticker"] = i
    assert len(col) == 9, f"BMO columns changed: {hdr}"
    out = []
    for r in d["data"]["rows"]:
        cells = [r[col[k]] for k in col if k != "ticker"]
        if all(c in ("—", "-", "") for c in cells):
            continue  # the page shows no breakdown for this fund
        per = {k: num(r[i]) for k, i in col.items() if k != "ticker"}
        out.append(rec(r[col["ticker"]], per, d.get("url", BMO_PAGE), f"BMO Global Asset Management – {d.get('tab')} (per unit)",
                       places=max(decimals(c) for c in cells)))
    return out


# ---------------------------------------------------------------- Purpose (per-fund pages, embedded JSON)
def purpose_fetch(year, ctx, catalog):
    pages = []
    paths = {f["website"].split("purposeinvest.com")[1].rstrip("/") for f in catalog if f["provider"] == "Purpose" and "purposeinvest.com/funds/" in (f.get("website") or "")}
    # fund pages move when Purpose renames a fund: also take every fund linked from the fund list
    try:
        for m in re.finditer(r'href="(/funds/[a-z0-9-]+)"', get(ctx, "https://www.purposeinvest.com/invest").text, re.I):
            paths.add(m.group(1))
    except Exception:
        pass
    paths = sorted(paths)
    for p in paths:
        url = "https://www.purposeinvest.com" + p + "/performance"
        r = ctx.session.get(url, timeout=60)
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
        if not m:
            pages.append({"p": p, "status": r.status_code, "url": r.url, "taxFactors": None}); continue
        fd = (json.loads(m.group(1)).get("props", {}).get("pageProps", {}) or {}).get("fundData") or {}
        tf = fd.get("taxFactors") or None
        if tf:
            tf = {k: [x for x in arr if str(x.get("Year")) >= str(year - 1)] for k, arr in tf.items()}
        pages.append({"p": p, "status": r.status_code, "url": r.url, "name": fd.get("name"),
                      "series": {k: {"name": v.get("name"), "code": v.get("code"), "type": v.get("type"), "currency": v.get("currency")}
                                 for k, v in (fd.get("series") or {}).items()}, "taxFactors": tf})
    return [("purpose.json", json.dumps({"pages": pages}, indent=1).encode(), "https://www.purposeinvest.com/funds")]


def purpose_parse(year, docs, sources):
    out = []
    for pg in json.loads(docs["purpose.json"])["pages"]:
        if not pg.get("taxFactors"):
            continue
        url = pg["url"] if "/funds/" in pg.get("url", "") else "https://www.purposeinvest.com" + pg["p"] + "/performance"
        for key, s in (pg.get("series") or {}).items():
            if s.get("type") != "etf" or not s.get("code"):
                continue
            row = next((x for x in pg["taxFactors"].get(key, []) if str(x.get("Year")) == str(year)), None)
            if not row:
                continue
            raw = [row.get(k) for k in ("cnd_dividend", "other_income", "capital_gains", "foreign_income", "foreign_taxes", "return_capital", "total_dist")]
            per = {"cdnDiv": num(row.get("cnd_dividend")), "other": num(row.get("other_income")), "capGain": num(row.get("capital_gains")),
                   "foreign": num(row.get("foreign_income")), "foreignTax": num(row.get("foreign_taxes")), "roc": num(row.get("return_capital")),
                   "total": num(row.get("total_dist")), "cash": num(row.get("total_cash_dist")), "notional": num(row.get("total_notional_cap_gain_dist"))}
            out.append(rec(s["code"], per, url, f"Purpose Investments – {pg.get('name') or ''} Tax Factors ({s.get('name')}, {year})",
                           places=max([decimals(x) for x in raw if x not in (0, None)] + [4]),
                           note="Purpose publishes Canadian dividends as one figure (eligible and non-eligible not split)." if per["cdnDiv"] else None))
    return out


# ---------------------------------------------------------------- CI (per-fund distributions panel)
def ci_fetch(year, ctx, catalog):
    from bs4 import BeautifulSoup
    pages = []
    for f in catalog:
        if f["provider"] != "CI Financial" or "cifinancial.com" not in (f.get("website") or ""):
            continue
        h = get(ctx, f["website"]).text
        m = re.search(r"get_fund_chunk\.html\?series_id=(\d+)&(?:amp;)?chunk=distributions", h)
        if not m:
            pages.append({"ticker": f["ticker"], "url": f["website"], "seriesId": None, "rows": None}); continue
        sid = m.group(1)
        dh = get(ctx, f"https://funds.cifinancial.com/en/ajax/get_fund_chunk.html?series_id={sid}&chunk=distributions&type=2").text
        soup = BeautifulSoup(dh, "html.parser")
        rows = None
        for t in soup.find_all("table"):
            if re.search("Eligible", t.get_text(), re.I):
                rows = [[c.get_text(strip=True) for c in tr.find_all(["td", "th"])] for tr in t.find_all("tr")]
        # the page must be the page of this ticker
        ok = re.search(r"\b" + re.escape(f["ticker"]) + r"\b", re.sub(r"<script.*?</script>", "", h, flags=re.S)) is not None
        pages.append({"ticker": f["ticker"], "url": f["website"], "seriesId": sid, "rows": rows if ok else None})
    return [("ci.json", json.dumps({"pages": pages}, indent=1).encode(), "https://funds.cifinancial.com/en/funds/ETFS")]


def ci_parse(year, docs, sources):
    out = []
    for pg in json.loads(docs["ci.json"])["pages"]:
        rows = pg.get("rows")
        if not rows:
            continue
        hdr = [h.lower() for h in rows[0]]
        m = {"total": "total", "cash": "cash", "reinvested": "notional", "eligible dividends": "elig", "non eligible dividends": "nonElig",
             "other income": "other", "capital gains": "capGain", "return of capital": "roc", "foreign income": "foreign", "foreign tax paid": "foreignTax"}
        col = {m[h]: i for i, h in enumerate(hdr) if h in m}
        assert len(col) == 10, f"CI columns changed: {hdr}"
        row = next((r for r in rows[1:] if r and r[0] == str(year)), None)
        if not row:
            continue
        comps = [row[col[k]] for k in KEYS if k in col]
        if all(c in ("-", "") for c in comps):
            continue  # year shown with totals only (breakdown not published yet)
        per = {k: num(row[i]) for k, i in col.items()}
        out.append(rec(pg["ticker"], per, pg["url"], f"CI Global Asset Management – fund page, Distributions: tax breakdown {year}",
                       places=max(decimals(c) for c in row[1:])))
    return out


# ---------------------------------------------------------------- Brompton (per-fund distribution tables, per record date)
# product page -> (product id is read from the page); term 39 = CAD class, 42 = USD class (as labelled on the pages)
BROMPTON = {
    "BFIN": ("brompton-north-american-financials-dividend-etf", "39"), "BFIN.U": ("brompton-north-american-financials-dividend-etf", "42"),
    "BDIV": ("brompton-global-dividend-growth-etf", "39"), "HIG": ("global-healthcare-income-growth-etf", "39"),
    "HIG.U": ("global-healthcare-income-growth-etf", "42"), "BGIE": ("brompton-global-infrastructure-etf", "39"),
    "BLOV": ("brompton-north-american-low-volatility-dividend-etf", "39"), "BMAX": ("brompton-enhanced-multi-asset-income-etf", "39"),
    "TLF": ("tech-leaders-income-etf", "39"), "TLF.U": ("tech-leaders-income-etf", "42"),
    "CLSA": ("brompton-split-corp-enhanced-equity-income-etf", "39"), "EDGF": ("european-dividend-growth-fund", "39"),
}


def brompton_fetch(year, ctx, catalog):
    from bs4 import BeautifulSoup
    pages = []
    pids = {}
    for tk, (slug, term) in BROMPTON.items():
        url = f"https://www.bromptongroup.com/product/{slug}/"
        if slug not in pids:
            h = get(ctx, url).text
            pids[slug] = re.search(r'current_product_id\s*=\s*"(\d+)"', h).group(1)
        r = ctx.session.post("https://www.bromptongroup.com/wp-admin/admin-ajax.php", timeout=60,
                             data={"action": "ajax_filter_distribution_template", "current_product_id": pids[slug],
                                   "current_term_id": term, "distribution_data_year": str(year), "tab_counter": "2"})
        soup = BeautifulSoup(r.text, "html.parser")
        rows = [[c.get_text(strip=True) for c in tr.find_all(["td", "th"])] for tr in soup.find_all("tr")]
        pages.append({"url": url, "productId": pids[slug], "termId": term, "rows": rows})
    return [("brompton.json", json.dumps({"pages": pages}, indent=1).encode(), "https://www.bromptongroup.com/")]


def brompton_parse(year, docs, sources):
    out = []
    pages = json.loads(docs["brompton.json"])["pages"]
    for tk, (slug, term) in BROMPTON.items():
        pg = next((p for p in pages if p["url"].rstrip("/").endswith(slug) and p["termId"] == term), None)
        if not pg or not pg["rows"]:
            continue
        hdr = [h.lower() for h in pg["rows"][0]]
        m = {"capital gains": "capGain", "eligible dividend": "elig", "foreign non- business income": "foreign",
             "foreign non- business income tax paid": "foreignTax", "other income": "other", "return of capital": "roc", "total distribution": "total"}
        col = {m[h]: i for i, h in enumerate(hdr) if h in m}
        assert len(col) == 7, f"Brompton columns changed: {hdr}"
        dates = [r for r in pg["rows"][1:] if r and re.search(rf"\b{year}\b", r[0])]
        if not dates:
            continue
        tot = next((r for r in pg["rows"] if r and r[0] == "Total"), None)
        if not tot:
            continue
        # the Total row has no Payment Date cell: shift by one
        vals = tot[1:]
        per = {k: num(vals[i - 2]) for k, i in col.items()}
        # each record date must add up too
        bad = [r[0] for r in dates if abs(sum(num(r[col[k]]) for k in ("capGain", "elig", "foreign", "other", "roc")) - abs(num(r[col["foreignTax"]])) - num(r[col["total"]])) > 0.00002]
        note = None
        if bad:
            note = "On the provider's page, the record date(s) " + ", ".join(bad) + " don't add up to the distribution."
        out.append(rec(tk, per, pg["url"], f"Brompton Funds – fund page, {year} distributions with tax breakdown (Total row)",
                       places=5, note=note))
        if bad:
            out[-1]["invalid"] = note
    return out


# ---------------------------------------------------------------- iShares (PDF, per distribution with Total rows)
ISHARES_PAGE = "https://www.blackrock.com/ca/investors/en/resources/tax-information-centre"


def ishares_fetch(year, ctx):
    url = f"https://www.blackrock.com/ca/investors/en/literature/tax-information/distribution-characteristics-{year}-q4-en-ca.pdf"
    return [("ishares.pdf", get(ctx, url).content, url)]


ISHARES_COLS = ["cash", "notional", "total", "elig", "nonElig", "other", "capGain", "roc", "foreign", "foreignTax"]


def ishares_parse(year, docs, sources):
    lines = pdf_lines(docs["ishares.pdf"])
    out = []
    hdr = {}
    for pi, top, ws in lines:
        for w in ws:
            if w["text"] in ("Eligible", "Non", "Other", "Capital", "Return", "Foreign", "Cash", "Reinvested"):
                hdr.setdefault(pi, {}).setdefault(w["text"], []).append((w["x0"] + w["x1"]) / 2)
    for pi, top, ws in lines:
        toks = [w["text"] for w in ws]
        if toks[:1] != ["Total"] or len(toks) != 12:
            continue
        tk, vals = toks[1], toks[2:]
        if not all(is_num(v) for v in vals):
            continue
        h = hdr.get(pi, {})
        try:
            xs = [min(h["Eligible"]), min(h["Non"]), min(h["Other"]), min(h["Capital"]), min(h["Return"]), min(h["Foreign"]), max(h["Foreign"])]
        except (KeyError, ValueError):
            raise AssertionError(f"iShares page {pi+1}: header not recognised")
        if xs != sorted(xs):
            raise AssertionError(f"iShares page {pi+1}: column order changed")
        for i, w in enumerate(ws[-7:]):
            cx = (w["x0"] + w["x1"]) / 2
            if min(range(7), key=lambda j: abs(xs[j] - cx)) != i:
                raise AssertionError(f"iShares page {pi+1}: {tk} value {w['text']} not under its column")
        per = {k: num(v) for k, v in zip(ISHARES_COLS, vals)}
        out.append(rec(tk, per, sources.get("ishares.pdf"), f"iShares – {year} Distribution Characteristics (Total rows)",
                       places=5))
    return out


PROVIDERS = {
    # catalog provider name -> (doc names, fetch, parse, needs_catalog)
    "Hamilton": (["hamilton.json"], hamilton_fetch, lambda y, d, s: hamilton_parse(y, d), False),
    "Harvest": (["harvest.pdf", "harvest-high-income-shares.pdf"], harvest_fetch, harvest_parse, False),
    "Global X": (["globalx.pdf"], globalx_fetch, globalx_parse, False),
    "Evolve": (["evolve.pdf"], evolve_fetch, evolve_parse, False),
    "Ninepoint": (["ninepoint.pdf"], ninepoint_fetch, ninepoint_parse, False),
    "BMO": (["bmo.json"], bmo_fetch, bmo_parse, False),
    "Purpose": (["purpose.json"], purpose_fetch, purpose_parse, True),
    "CI Financial": (["ci.json"], ci_fetch, ci_parse, True),
    "Brompton": (["brompton.json"], brompton_fetch, brompton_parse, True),
    "iShares": (["ishares.pdf"], ishares_fetch, ishares_parse, False),
}
