# Covered Call Portfolio

A dashboard for a portfolio of Canadian covered call ETFs, built on data from Yahoo Finance and fund providers.

**https://coveredcallportfolio.com/** (GitHub Pages, custom domain set by the `CNAME` file) is the download page for the Windows app on the Microsoft Store (`index.html`, images in `site/`). The dashboard itself is `app/dashboard.html`: the desktop app downloads it from there, and opened in a web browser it sends visitors to the home page. (The repository is public, so this only keeps casual visitors on the download page.)

It shows the portfolio's projected income, distribution yield, MER, combined AUM, coverage, moneyness and leverage. It also has a chart of each fund's share of distributions, the monthly distribution history, and a holdings table. Click any holding for its full detail page.

Use **Edit portfolio** to:

- create, rename, duplicate, switch between and delete portfolios
- add or remove funds
- enter the share count and either the cost per share or the total book cost for each holding (book cost = shares × cost per share)

Shares switch the portfolio to market-value weighting and add a **Positions** section with market value, book cost, unrealized gain/loss and yield on cost. You can enter each fund's distribution **tax breakdown** on its detail page; the summary then splits projected income into eligible dividends, capital gains, return of capital and other categories.

The **Screener** page searches all 484 funds for candidates. One-click presets (such as *Steady or growing income* and *Rock solid*) set plain-English filters for distribution cuts, 12-month payout change, yield, distance from the 52-week high, 52-week price swing, fund age, MER, AUM, leverage and category. Matches are ranked by a steadiness score out of 100 and can be added to any portfolio in one click. Your own filter sets can be saved as presets. The snapshot has no daily price history, so price stability is judged from the 52-week high and low.

**Settings** (the sliders button at the top right) sets where you invest from. *Canada* shows amounts in CAD and the Canadian tax breakdowns. *United States* shows amounts in USD, calls book cost *cost basis*, and folds the Canadian tax breakdowns away under a note for US investors (T3/T5 slips, withholding, PFIC rules). A first visit from a US time zone starts in the US setting. The CAD/USD switch still works either way.

Outside the desktop app (a local copy of the page), everything is saved in the browser's local storage. People who used the old web version can save their portfolios from the home page (**Export my portfolios** appears when that browser has some) and Import them in the app. **Export** writes every portfolio and tax breakdown to a JSON file, and **Import** adds them back in this or another browser.

## Windows desktop app

Download **Covered-Call-Portfolio-Setup.exe** from the [latest release](https://github.com/ryanfpasta/covered-call-portfolio/releases/latest) and run it. The app shows the same dashboard, but:

- portfolios are saved to `Documents\Covered Call Portfolio\My Portfolios.json` (with a dated copy in `Backups` each day), so clearing a browser can't erase them;
- on start-up it reads the website's `app/version.json` and, when the site has a newer build, downloads `app/dashboard.html` and uses it. Offline, it uses the newest copy it already has.

- from v1.0.5, prices are live during the trading day: while the Toronto market is open (weekdays 9:30 AM to 4 PM Eastern), the app fetches delayed quotes from Yahoo Finance (about 15 minutes behind) every minute for the funds in your portfolios and every 10 minutes for the whole catalogue, and market values, gain/loss, yields, today's change and USD/CAD update with them. It pauses while the window is minimized, and offline it keeps the last daily prices. The page can't call Yahoo Finance itself (Yahoo doesn't allow requests from other sites), so it asks the app through `window.ccpDesktop.yahoo(path)`; `desktop/yahoo.js` lists the Yahoo paths it allows.

To move portfolios from the website into the app, Export on the website and Import in the app. The installer is not code-signed, so Windows SmartScreen asks once: **More info → Run anyway**.

The app lives in `desktop/` (Electron). `.github/workflows/desktop.yml` builds the installer on Windows and publishes it as a GitHub Release whenever `desktop/` changes on `main`, or when run by hand. Bump `version` in `desktop/package.json` for a new installer; dashboard changes alone don't need one.

## Files

- `index.html` — the home page: a download page for the Microsoft Store app (hand-written; screenshots and icons in `site/`)
- `app/dashboard.html` — the built, self-contained dashboard (written by `src/build.py`)
- `src/dashboard.src.html` — page source with a data placeholder
- `app/version.json` — the build id and checksum of `app/dashboard.html`; the desktop app (v1.0.4+) reads it to know when to update
- `version.json` — for desktop apps v1.0.3 and older, which read it and `index.html`: it keeps their last build id so they keep their dashboard, and tells them a new app version is out
- `src/build.py` — embeds `data/catalog.json` into the page and writes `app/dashboard.html`, `app/version.json` and `version.json`: `cd src && python3 build.py`
- `desktop/` — the Windows app (`main.js`, `preload.js`); `npm install && npm start` runs it from source
- `data/funds.json` — the funds we list, plus facts kept by hand (category, coverage, moneyness, leverage, website)
- `src/funds.py` — rebuilds `data/catalog.json` from `data/funds.json` and Yahoo Finance each evening (names, distributions, yields, expense ratios, net assets)
- `data/catalog.json` — the fund catalog the page embeds
- `data/extra-funds.json` — funds added by hand with their own data from the provider's site (Canadian Banc Corp., BK). `funds.py` and `build.py` keep them in the catalog, `src/prices.py` refreshes their prices and `src/extra_funds.py` adds each new distribution
- `data/tax-extra.json` — official tax breakdowns the yearly scraper doesn't collect (BK's, from its T5 filing on CDS); `build.py` lays them over `data/tax.json`

Figures are indicative and for information only. They are not investment advice.
