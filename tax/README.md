# Official tax breakdowns

`tax/scrape.py` collects each fund's distribution tax breakdown (T3 factors: eligible and non-eligible
dividends, capital gains, return of capital, foreign and other income) from the provider's own published
document, and writes `data/tax.json`, which `src/build.py` puts into the dashboard.

- **Official documents only, never estimated.** Each fund keeps the published per-unit figures, the tax year,
  the document title and its link. Percentages are the published figures divided by the published total
  (Harvest prints its own percentages, which are used as printed).
- **Checked.** A fund whose published parts don't add up to its published total is left blank and listed in
  `REPORT.md`. Parsers check column headers and positions, so a changed layout stops with an error instead of
  reading the wrong column.
- **Copies kept.** The documents are saved in `tax/docs/<year>/` with `manifest.json` (link, date, SHA-256).
- **Your own figures win.** Anything entered on a fund's page in the dashboard replaces the official figures
  in that browser; "Use official figures" goes back. Fixes for everyone go in `tax/overrides.json`
  (`{"TICKER": {same shape as a data/tax.json fund, "year": 2025, "source": "<link>"}}`).

## Each year

The **Tax breakdowns** GitHub Action runs on the 1st and 15th of February to May and opens a pull request
with the new year's figures and `REPORT.md`. Run it by hand from the Actions tab with a tax year if needed.
Some provider sites refuse cloud servers; when a download fails the report says so, and the document can be
saved into `tax/docs/<year>/` by hand (the file name the parser expects is in `providers.py`), then:

    python3 tax/scrape.py --year 2025     # read the saved documents
    cd src && python3 build.py            # rebuild the site

## Providers covered

Hamilton, Harvest, Global X, Evolve, Ninepoint, BMO, Purpose, CI, Brompton and iShares. Not yet covered:
Vanguard, CIBC, JPMorgan, RBC, Mulvihill, National Bank, Middlefield, Fidelity, 3iQ (about 25 funds).
CDRs and single stocks have no fund tax breakdown.
