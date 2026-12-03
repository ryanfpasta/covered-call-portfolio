# Covered Call Portfolio

A dashboard for a portfolio of Canadian covered call ETFs, built on data from [coveredcalldirectory.com](https://coveredcalldirectory.com/).

Live at **https://coveredcallportfolio.com/** (GitHub Pages, custom domain set by the `CNAME` file; the old ryanfpasta.github.io address redirects there).

It shows the portfolio's projected income, distribution yield, MER, combined AUM, coverage, moneyness and leverage. It also has a chart of each fund's share of distributions, the monthly distribution history, and a holdings table. Click any holding for its full detail page.

Use **Edit portfolio** to:

- create, rename, duplicate, switch between and delete portfolios
- add or remove funds
- enter the share count and either the cost per share or the total book cost for each holding (book cost = shares × cost per share)

Shares switch the portfolio to market-value weighting and add a **Positions** section with market value, book cost, unrealized gain/loss and yield on cost. You can enter each fund's distribution **tax breakdown** on its detail page; the summary then splits projected income into eligible dividends, capital gains, return of capital and other categories.

The **Screener** page searches all 484 funds for candidates. One-click presets (such as *Steady or growing income* and *Rock solid*) set plain-English filters for distribution cuts, 12-month payout change, yield, distance from the 52-week high, 52-week price swing, fund age, MER, AUM, leverage and category. Matches are ranked by a steadiness score out of 100 and can be added to any portfolio in one click. Your own filter sets can be saved as presets. The snapshot has no daily price history, so price stability is judged from the 52-week high and low.

**Settings** (the sliders button at the top right) sets where you invest from. *Canada* shows amounts in CAD and the Canadian tax breakdowns. *United States* shows amounts in USD, calls book cost *cost basis*, and folds the Canadian tax breakdowns away under a note for US investors (T3/T5 slips, withholding, PFIC rules). A first visit from a US time zone starts in the US setting. The CAD/USD switch still works either way.

On the website, everything is saved in your browser's local storage. **Export** writes every portfolio and tax breakdown to a JSON file, and **Import** adds them back in this or another browser.

## Windows desktop app

Download **Covered-Call-Portfolio-Setup.exe** from the [latest release](https://github.com/ryanfpasta/covered-call-portfolio/releases/latest) and run it. The app shows the same dashboard, but:

- portfolios are saved to `Documents\Covered Call Portfolio\My Portfolios.json` (with a dated copy in `Backups` each day), so clearing a browser can't erase them;
- on start-up it reads the website's `version.json` and, when the site has a newer build, downloads `index.html` and uses it. Offline, it uses the newest copy it already has.

To move portfolios from the website into the app, Export on the website and Import in the app. The installer is not code-signed, so Windows SmartScreen asks once: **More info → Run anyway**.

The app lives in `desktop/` (Electron). `.github/workflows/desktop.yml` builds the installer on Windows and publishes it as a GitHub Release whenever `desktop/` changes on `main`, or when run by hand. Bump `version` in `desktop/package.json` for a new installer; dashboard changes alone don't need one.

## Files

- `index.html` — the built, self-contained page served by GitHub Pages
- `src/dashboard.src.html` — page source with a data placeholder
- `version.json` — the build id and checksum of `index.html`; the desktop app reads it to know when to update
- `src/build.py` — embeds `data/catalog.json` into the page and writes `index.html` and `version.json`: `cd src && python3 build.py`
- `desktop/` — the Windows app (`main.js`, `preload.js`); `npm install && npm start` runs it from source
- `src/convert.py` — turns a raw directory snapshot into `data/catalog.json`
- `data/catalog.json` — fund catalog snapshot (the directory's 484 funds plus any added by hand)
- `data/extra-funds.json` — funds the directory doesn't list, added by hand from the provider's own site (Canadian Banc Corp., BK). `convert.py` and `build.py` merge them into the catalog, `src/prices.py` refreshes their prices and `src/extra_funds.py` adds each new distribution
- `data/tax-extra.json` — official tax breakdowns the yearly scraper doesn't collect (BK's, from its T5 filing on CDS); `build.py` lays them over `data/tax.json`

Figures are indicative and for information only. They are not investment advice.
