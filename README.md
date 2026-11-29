# Covered Call Portfolio

A dashboard for a portfolio of Canadian covered call ETFs, built on data from [coveredcalldirectory.com](https://coveredcalldirectory.com/).

It shows the portfolio's projected income, distribution yield, MER, combined AUM, coverage, moneyness and leverage. It also has a chart of each fund's share of distributions, the monthly distribution history, and a holdings table. Click any holding for its full detail page.

Use **Edit portfolio** to:

- create, rename, duplicate, switch between and delete portfolios
- add or remove funds
- enter the share count and either the cost per share or the total book cost for each holding (book cost = shares × cost per share)

Shares switch the portfolio to market-value weighting and add a **Positions** section with market value, book cost, unrealized gain/loss and yield on cost. You can enter each fund's distribution **tax breakdown** on its detail page; the summary then splits projected income into eligible dividends, capital gains, return of capital and other categories.

The **Screener** page searches all 484 funds for candidates. One-click presets (such as *Steady or growing income* and *Rock solid*) set plain-English filters for distribution cuts, 12-month payout change, yield, distance from the 52-week high, 52-week price swing, fund age, MER, AUM, leverage and category. Matches are ranked by a steadiness score out of 100 and can be added to any portfolio in one click. Your own filter sets can be saved as presets. The snapshot has no daily price history, so price stability is judged from the 52-week high and low.

Everything is saved in your browser's local storage. **Export** writes every portfolio and tax breakdown to a JSON file, and **Import** adds them back in this or another browser.

## Files

- `index.html` — the built, self-contained page served by GitHub Pages
- `src/dashboard.src.html` — page source with a data placeholder
- `src/build.py` — embeds `data/catalog.json` into the page: `cd src && python3 build.py && cp dashboard.html ../index.html`
- `src/convert.py` — turns a raw directory snapshot into `data/catalog.json`
- `data/catalog.json` — fund catalog snapshot (484 funds)

Figures are indicative and for information only. They are not investment advice.
