"""Collect official distribution tax breakdowns (T3/T5 factors) for every fund in the catalog.

    python3 tax/scrape.py --year 2025 --fetch      # download each provider's document into tax/docs/2025/, then parse
    python3 tax/scrape.py --year 2025              # parse the documents already in tax/docs/2025/

Writes
  data/tax.json      the breakdowns the dashboard ships with (per unit, % of total, tax year, source link)
  tax/REPORT.md      what was found, and every catalog fund left blank with the reason

Rules (from Ryan): official provider documents only, never estimated. Each record keeps the published per-unit
figures; percentages are those figures divided by the published total (or the provider's own percentages where
it prints them). A record whose parts don't add up to its total is dropped and reported, not "fixed".
Manual corrections go in tax/overrides.json (same shape as a data/tax.json fund entry, plus a "source").
"""
import argparse, datetime, hashlib, json, os, sys, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import providers as P  # noqa: E402

NOT_FUNDS = {"CDR (Cboe Canada)": "Canadian Depositary Receipt of a single foreign company: no fund T3 breakdown (the dividends are foreign income).",
             "TSX Stock": "An individual company's shares: no fund T3 breakdown (dividends are reported on a T5 by the company)."}
# catalog ticker -> ticker the provider now uses in its own documents
ALIASES = {"RBCY": ("RYY", "Purpose now lists this fund as RYY (Purpose Yield Shares RY-Linked ETF); figures are from that listing.")}
DOC_OVERRIDES = {}  # provider key -> URL, if a provider moves its document and the link finder can't see it


class Ctx:
    def __init__(self):
        import requests
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": P.UA, "Accept-Language": "en-CA,en;q=0.9"})

    def override(self, key):
        return DOC_OVERRIDES.get(key)


def check(r):
    """Return None if the published parts add up to the published total, else a reason."""
    u = r["perUnit"]
    tot = u.get("total", 0.0)
    if tot <= 0:
        return "no distributions in the year"
    parts = sum(u[k] for k in P.KEYS if k != "foreignTax") - u["foreignTax"]
    if "pct" in r:  # provider printed the percentages (Harvest): those must add to 100
        p = r["pct"]
        s = sum(p.get(k, 0) for k in P.KEYS if k != "foreignTax") - p.get("foreignTax", 0)
        if abs(s - 100) > 0.05:
            return f"percentages add up to {s:.2f}%, not 100%"
        if abs(parts - tot) > 0.006 * 7:
            return f"per-unit parts add up to {parts:.4f}, total is {tot:.4f}"
        return None
    places = r.get("places") or 4
    tol = 0.5 * 10 ** (-places) * 8 + 1e-9
    if abs(parts - tot) > tol:
        return f"parts add up to {parts:.6f} but the total is {tot:.6f}"
    if r.get("invalid"):
        return r["invalid"]
    if any(u[k] < -1e-9 for k in P.KEYS):
        return "a negative component"
    return None


def shares(r):
    """Percent of the year's total distribution in each category the dashboard shows (foreign is net of withholding)."""
    u, tot = r["perUnit"], r["perUnit"]["total"]
    if "pct" in r:
        p = r["pct"]
        net = {k: p.get(k, 0.0) for k in ("elig", "nonElig", "cdnDiv", "other", "capGain", "roc")}
        net["foreign"] = p.get("foreign", 0.0) - p.get("foreignTax", 0.0)
    else:
        net = {k: u[k] / tot * 100 for k in ("elig", "nonElig", "cdnDiv", "other", "capGain", "roc")}
        net["foreign"] = (u["foreign"] - u["foreignTax"]) / tot * 100
    return {k: round(v, 4) for k, v in net.items() if abs(v) >= 0.00005}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=datetime.date.today().year - 1)
    ap.add_argument("--fetch", action="store_true", help="download the documents first")
    ap.add_argument("--only", help="comma-separated catalog provider names")
    a = ap.parse_args()
    year = a.year
    catalog = json.load(open(os.path.join(ROOT, "data", "catalog.json"), encoding="utf-8"))["funds"]
    docdir = os.path.join(HERE, "docs", str(year))
    os.makedirs(docdir, exist_ok=True)
    man_path = os.path.join(docdir, "manifest.json")
    manifest = json.load(open(man_path)) if os.path.exists(man_path) else {}
    only = set(a.only.split(",")) if a.only else None
    fetch_errors = {}

    if a.fetch:
        ctx = Ctx()
        for prov, (names, fetch, parse, needs_cat) in P.PROVIDERS.items():
            if only and prov not in only:
                continue
            try:
                got = fetch(year, ctx, catalog) if needs_cat else fetch(year, ctx)
                for name, data, url in got:
                    open(os.path.join(docdir, name), "wb").write(data)
                    manifest[name] = {"provider": prov, "url": url, "fetched": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                      "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
                print(f"fetched {prov}: {', '.join(n for n, _, _ in got)}")
            except Exception as e:
                fetch_errors[prov] = f"{type(e).__name__}: {e}"
                print(f"FETCH FAILED {prov}: {e}", file=sys.stderr)
        json.dump(manifest, open(man_path, "w"), indent=1, sort_keys=True)

    sources = {n: m["url"] for n, m in manifest.items()}
    parsed, parse_errors, prov_found = {}, {}, {}
    for prov, (names, fetch, parse, needs_cat) in P.PROVIDERS.items():
        docs = {n: open(os.path.join(docdir, n), "rb").read() for n in names if os.path.exists(os.path.join(docdir, n))}
        if not docs:
            parse_errors[prov] = fetch_errors.get(prov, "document not downloaded")
            continue
        try:
            recs = parse(year, docs, sources)
        except Exception as e:
            traceback.print_exc()
            parse_errors[prov] = f"{type(e).__name__}: {e}"
            continue
        prov_found[prov] = len(recs)
        for r in recs:
            r["provider"] = prov
            parsed.setdefault(r["ticker"], r)

    overrides_path = os.path.join(HERE, "overrides.json")
    overrides = json.load(open(overrides_path)) if os.path.exists(overrides_path) else {}

    funds, missing, invalid = {}, {}, {}
    for f in catalog:
        tk = str(f["ticker"]).upper()
        if tk in overrides and str(overrides[tk].get("year")) == str(year):
            funds[tk] = overrides[tk]; funds[tk]["override"] = True
            continue
        if f["provider"] in NOT_FUNDS:
            missing[tk] = NOT_FUNDS[f["provider"]]; continue
        r = parsed.get(tk)
        if r is None and tk in ALIASES and ALIASES[tk][0] in parsed:
            r = dict(parsed[ALIASES[tk][0]]); r["note"] = " ".join(x for x in (r.get("note"), ALIASES[tk][1]) if x)
        if r is None:
            inc = f.get("inception") or ""
            if inc and inc > f"{year}-12-31":
                missing[tk] = f"Launched after the {year} tax year: the first breakdown comes with the next tax year's documents."
            elif f["provider"] not in P.PROVIDERS:
                missing[tk] = f"{f['provider']}'s {year} tax breakdown isn't collected by the script yet."
            elif f["provider"] in parse_errors:
                missing[tk] = f"{f['provider']}'s document could not be read: {parse_errors[f['provider']]}"
            else:
                missing[tk] = f"Not listed in {f['provider']}'s {year} tax breakdown."
            continue
        why = check(r)
        if why:
            (missing if why == "no distributions in the year" else invalid)[tk] = (
                f"{f['provider']} shows no distributions with a tax breakdown for {year}." if why == "no distributions in the year"
                else f"{f['provider']}'s published figures don't add up ({why}), so the breakdown is left blank.")
            continue
        out = {"year": year, "provider": f["provider"], "source": r["source"], "doc": r["docTitle"],
               "perUnit": {k: v for k, v in r["perUnit"].items() if v}, "pct": shares(r)}
        if r.get("note"):
            out["note"] = r["note"]
        funds[tk] = out

    res = {"year": year, "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "about": "Official per-unit tax breakdowns from each provider's published document. pct = share of the year's total distribution (foreign income net of tax withheld).",
           "funds": dict(sorted(funds.items())), "missing": dict(sorted({**missing, **invalid}.items()))}
    json.dump(res, open(os.path.join(ROOT, "data", "tax.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)

    # ---- report
    by_prov = {}
    for f in catalog:
        by_prov.setdefault(f["provider"], []).append(str(f["ticker"]).upper())
    L = [f"# Tax breakdowns, {year} tax year", "", f"Generated {res['generated']}. {len(funds)} of {len(catalog)} catalog funds have an official breakdown; {len(res['missing'])} are blank.", "",
         "| Provider | Funds in catalog | With breakdown | Blank | Source |", "|---|---:|---:|---:|---|"]
    for prov, tks in sorted(by_prov.items(), key=lambda kv: -len(kv[1])):
        n = sum(1 for t in tks if t in funds)
        srcs = sorted({funds[t]["source"] for t in tks if t in funds})
        src = "; ".join(srcs[:1]) + (f" (+{len(srcs)-1} pages)" if len(srcs) > 1 else "")
        L.append(f"| {prov} | {len(tks)} | {n} | {len(tks)-n} | {src or '—'} |")
    if invalid:
        L += ["", "## Published figures that don't add up (left blank)", ""] + [f"- **{t}**: {w}" for t, w in sorted(invalid.items())]
    if parse_errors:
        L += ["", "## Documents that could not be read", ""] + [f"- **{p}**: {e}" for p, e in parse_errors.items()]
    L += ["", "## Blank funds and why", ""]
    groups = {}
    for t, w in sorted(missing.items()):
        groups.setdefault(w, []).append(t)
    for w, tks in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        L.append(f"- {w} ({len(tks)}): {', '.join(tks)}")
    open(os.path.join(HERE, "REPORT.md"), "w").write("\n".join(L) + "\n")
    print(f"{len(funds)} funds with a {year} breakdown, {len(missing)} blank, {len(invalid)} rejected; parsed per provider: {prov_found}")
    if parse_errors:
        print("parse errors:", parse_errors, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
