# Covered Call Portfolio

A dashboard for a portfolio of Canadian covered call ETFs, built on data from [coveredcalldirectory.com](https://coveredcalldirectory.com/).

It shows the portfolio's projected income, distribution yield, MER, combined AUM, coverage, moneyness and leverage. It also has a chart of each fund's share of distributions, the monthly distribution history, and a holdings table. Click any holding for its full detail page.

Use **Edit portfolio** to:

- create, rename, duplicate, switch between and delete portfolios
- add or remove funds
- enter the share count and total book cost for each holding

Shares switch the portfolio to market-value weighting and add a **Positions** section with market value, book cost, unrealized gain/loss and yield on cost. You can enter each fund's distribution **tax breakdown** on its detail page; the summary then splits projected income into eligible dividends, capital gains, return of capital and other categories.

Everything is saved in your browser's local storage. **Export** writes every portfolio and tax breakdown to a JSON file, and **Import** adds them back in this or another browser.

## Files

- `index.html` — the built, self-contained page served by GitHub Pages
- `src/dashboard.src.html` — page source with a data placeholder
- `src/build.py` — embeds `data/catalog.json` into the page: `cd src && python3 build.py && cp dashboard.html ../index.html`
- `src/convert.py` — turns a raw directory snapshot into `data/catalog.json`
- `data/catalog.json` — fund catalog snapshot (484 funds)

Figures are indicative and for information only. They are not investment advice.
