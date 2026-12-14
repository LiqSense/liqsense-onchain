<p align="center">
  <img src="docs/hero.png" alt="LiqSense On-chain: the liquidation map for Jupiter Perps" width="100%">
</p>

<h1 align="center">LiqSense On-chain</h1>

<p align="center"><b>The liquidation map for Jupiter Perps, read straight from Solana.</b><br>
Every open position, its exact liquidation price, and a public scorecard of how close we get.</p>

<p align="center">
  <a href="https://liqsense.github.io/liqsense-onchain/"><b>▶ Open the live app</b></a> ·
  <a href="#proof-it-works-predicted-vs-actual-liquidations">Accuracy</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#run-it-yourself">Run it yourself</a> ·
  <a href="https://x.com/LiqSense/status/2130122991656935840">Demo video (2 min)</a> ·
  <a href="https://x.com/LiqSense">@LiqSense</a>
</p>

<p align="center">
  <img alt="Solana mainnet" src="https://img.shields.io/badge/data-Solana%20mainnet-9d8cff">
  <img alt="Updates" src="https://img.shields.io/badge/updates-every%20~5%20min-2fd6a3">
  <a href="https://www.coingecko.com/en/api"><img alt="Data provided by CoinGecko API" src="https://img.shields.io/badge/data-CoinGecko%20API-8dc63f"></a>
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-5ec8ff">
</p>

---

**Most liquidation maps guess.** They take exchange open interest and spread it over made-up leverage tiers. On Solana we don't have to guess: every Jupiter Perps trade is a public account. LiqSense On-chain reads all of them, computes each position's liquidation price with Jupiter's own formula (borrow fees included), and shows where forced selling and buying is stacked.

![The SOL liquidation map](docs/map.png)

## What you get

| | |
|---|---|
| **Liquidation map** | Position size liquidated per price level, ±5/10/20% around price, with running totals. SOL, ETH, BTC. |
| **Closest to liquidation** | The biggest positions within 10% of their level, each linked to its account on Solscan. |
| **Check live on Solana** | One click re-reads those accounts from Solana in your browser and recomputes the levels. Nothing to trust. |
| **Check your own positions** | Paste a wallet and see how far each of its Jupiter positions is from liquidation, read live. |
| **On-chain vs exchanges** | Jupiter's exact open interest next to perp exchange open interest (data provided by [CoinGecko API](https://www.coingecko.com/en/api)). |
| **7-day history** | How much size sits within 5% of liquidation, every 5 minutes. |
| **Does it work?** | The site grades itself: every liquidation a keeper actually executes on Solana is compared with the level we predicted. |
| **Estimated vs exact** (new) | The standard exchange-style liquidation estimate, rebuilt from CoinGecko data, next to the exact map from Solana: where they agree, the biggest false signal and the biggest blind spot. Plus funding across exchanges. |

## Proof it works: predicted vs actual liquidations

On every run, positions that were open last time and are gone now are checked on Solana (`indexer/accuracy.py`). The position account's latest transaction says whether a keeper liquidated it (Jupiter's `Liquidate` instruction is in its logs) or the trader closed it. For each real liquidation we compare our predicted level with the market price at that moment, from CoinGecko's 5-minute price history.

Latest 7-day window (Dec 7): **400 closed positions checked, 53 were real keeper liquidations ($548K). Median miss 0.28%, 98% within 1%, 100% within 2%.**

First day (Dec 4): **71 liquidations caught across SOL, ETH and BTC ($6.57M), median miss 0.38%, 82% within 1%, 96% within 2%.** The two biggest: a $1.8M long predicted at $65.94 and liquidated at $65.92, and a $1.69M long predicted at $62.69 and liquidated with SOL at $62.52. The live numbers and every transaction are on the site.

![How far off each prediction was: our level vs the market price when the keeper liquidated it](docs/accuracy.png)

## New: Estimated vs exact (built Dec 14 to 15)

Exchange liquidation maps can't see positions. They take open interest, assume a mix of leverage, assume people opened where volume traded, and draw where those guessed positions would be liquidated. We rebuild that standard estimate from CoinGecko data (`indexer/estimate.py`) and put it next to the exact map we read from Solana:

- **Size being spread:** perp open interest across every exchange CoinGecko tracks (`/derivatives`).
- **Where positions were opened:** 7 days of hourly prices and volume (`/coins/{id}/market_chart?days=7`), weighted by volume with a 48-hour half-life.
- **Leverage mix:** 5x, 10x, 20x, 25x, 50x and 100x with 0.5% maintenance margin. The assumptions are printed on the site so anyone can disagree with them.

![Estimated vs exact on SOL, live data from Dec 13: the dashed outlines are the exchange-style estimate, the solid bars are the real positions on Solana](docs/estimate.png)

Both maps are scaled to their own totals (each side as a share per 1% of price), so the comparison is about shape, not size. The card shows how much of each map the two models agree on, how much each puts within 5% of price, the **biggest false signal** (a cluster the estimate shows that isn't on-chain) and the **biggest blind spot** (a real cluster the estimate misses). It also shows open-interest-weighted funding across exchanges from the same CoinGecko data.

Jupiter is its own venue, so this compares the standard method with the real shape of one public book, not two copies of the same book. It answers a practical question: if a trader only had the estimate, where would they be wrong?

## How it works

1. **Read.** `indexer/build.py` scans program `PERPHjGBqRHArX4DySjwM6UJHiR3sWAatqfdBS2qQJu` for Position accounts on the SOL, ETH and BTC custodies. Jupiter keeps closed positions around for reuse (about 900k accounts, only ~5k open), so the scan downloads just 8 bytes per account (`sizeUsd`), keeps the open ones, then fetches those in batches of 100. With an RPC that supports `getProgramAccountsV2` (Helius, Alchemy) later runs only fetch accounts that changed since the last slot.
2. **Decode.** Size, entry, collateral, side and the borrow-fee snapshot come from the raw account bytes (`indexer/jupiter_perps.py`, layout documented in the file).
3. **Compute.** `liq = entry ∓ (collateral − 0.06% close fee − accrued borrow fee − size/500) × entry / size`. Borrow fees accrue on each position's *collateral* custody (the coin for longs, the stablecoin for shorts) and are read live from the custody accounts.
4. **Publish.** A GitHub Action runs the indexer, writes small JSON files, and deploys the static site to GitHub Pages. No server, no database, free to run.

Sanity check, logged on every run: how many longs have an estimated level above price and shorts below it. Positions that far gone would already have been liquidated by Jupiter's keepers, so this should be zero. It was zero on all three markets in our test run on Dec 4.

**Limits.** Levels are estimates: they exclude price impact on close and the small gap between Jupiter's oracle and the CoinGecko price shown. Traders can add collateral or close at any time. Market data, not financial advice.

## How CoinGecko API is used

CoinGecko data is half of what the site says, and the whole of the new Estimated vs exact model. Positions come from Solana; everything that puts them in market context comes from CoinGecko:

- **`/simple/price`**: the price every liquidation level is measured against, and the 24h change. The site refreshes it every 30 seconds.
- **`/derivatives`**: perp open interest on every major exchange, shown next to Jupiter's exact on-chain open interest ("On-chain vs exchanges").
- **`/coins/{id}/market_chart/range`**: 5-minute price history, used by the accuracy tracker to find the market price at the exact moment each position was liquidated.
- **`/coins/{id}/market_chart?days=7`** (new): hourly prices and volume, the entry distribution behind the exchange-style estimate in **Estimated vs exact**.
- **`/derivatives`** is also used for **funding**: open-interest-weighted funding and how many venues pay longs or shorts.

"Data provided by CoinGecko API", linked to coingecko.com as the [attribution guide](https://brand.coingecko.com/resources/attribution-guide) asks, is shown under the price, on the exchanges chart, in the accuracy card, in the closest-to-liquidation table and in the footer. The key lives only in GitHub secrets (see `.env.example`).

## How Solana is used

The product only exists because Solana positions are public accounts:

- Every Jupiter Perps `Position` account is read straight from mainnet (program `PERPHjGBqRHArX4DySjwM6UJHiR3sWAatqfdBS2qQJu`) and decoded from raw bytes, plus the custody accounts for live borrow rates.
- **Check live on Solana** re-reads the biggest positions from an RPC node in your browser, and **wallet lookup** finds any wallet's positions with `getProgramAccounts`, also in the browser.
- The accuracy tracker reads each closed position's transaction (`getSignaturesForAddress` + `getTransaction`) to tell a keeper liquidation from a trader closing. Every row links to Solscan.


## Run it yourself

```bash
cp .env.example .env              # optional: add your keys, then: set -a; . ./.env; set +a
python3 indexer/build.py          # writes site/data/*.json (stdlib only, Python 3.9+)
cd site && python3 -m http.server # open http://localhost:8000
python3 -m unittest discover -s tests
```

Optional environment: `RPC_URL` (your RPC; recommended, the public endpoint throttles big scans), `RPC_V2=1` (incremental updates), `COINGECKO_API_KEY` + `COINGECKO_PLAN` (`pro` or `demo`; without a key the public API is used), `COINS` (default `SOL,ETH,BTC`).

## Deploy your own copy

1. Fork this repo.
2. Settings → Pages → Source: **GitHub Actions**.
3. Settings → Secrets and variables → Actions: add `COINGECKO_API_KEY` and, recommended, `RPC_URL` (e.g. a free Helius endpoint). If that RPC supports `getProgramAccountsV2`, add the variable `RPC_V2` = `1`.
4. Actions → *Index Jupiter Perps and publish* → Run workflow.

Keys only ever live in repository secrets. Never commit them.

## Built for

- **Superteam × CoinGecko Long Tail hackathon**, one track only: **Analytics, Data & Media**.
- **Solana Foundation Perps and Prediction Markets hackathon** (data, analytics, risk dashboards).

Demo video (1:53): https://x.com/LiqSense/status/2130122991656935840

## Changes since Dec 1

This repository was started on **Dec 1 2026, during the hackathon**, and everything in it was written from scratch in the build window. It is not a template, starter or Builder Kit recipe, and no earlier code is reused. Built from Dec 1:

- the Jupiter Perps account decoder (raw bytes, layout documented in `indexer/jupiter_perps.py`)
- the borrow-fee-aware liquidation engine and its unit tests
- the indexer, including the 8-byte pre-scan and incremental updates
- the public site: liquidation map, closest-to-liquidation table, on-chain vs exchanges, 7-day history
- live verification and wallet lookup in the browser, straight against Solana
- the accuracy tracker that grades every prediction against real keeper liquidations
- **Estimated vs exact** (Dec 14 to 15): the exchange-style estimate rebuilt from CoinGecko open interest, hourly volume and funding, compared with the exact on-chain map, with its own tests (`tests/test_estimate.py`)

Before the hackathon LiqSense only published daily exchange-based liquidation maps on X and Telegram (estimates, no code shared with this project). This project is the new on-chain layer. Every number in this README and on the site comes from real mainnet data and links to its transaction.

## Credits

Built by **LiqSense**. Questions, ideas or want to build on this? Reach out on X: [@LiqSense](https://x.com/LiqSense).


Prices and exchange open interest: **data provided by [CoinGecko API](https://www.coingecko.com/en/api)**. Positions: read from Solana mainnet. Not affiliated with Jupiter.

MIT License.
