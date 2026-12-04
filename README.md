# LiqSense On-chain: the Jupiter Perps liquidation map

**Every open Jupiter Perps position, read straight from Solana. See exactly where SOL, ETH and BTC longs and shorts get liquidated.**

Most liquidation maps guess. They take exchange open interest and spread it across made-up leverage tiers. On Solana we don't have to guess: every Jupiter Perps trade is a public account. LiqSense On-chain reads all of them, computes each position's liquidation price with Jupiter's own formula (borrow fees included), and shows where forced selling and buying is stacked.

- **Live site:** https://liqsense.github.io/liqsense-onchain/ (price live every 30 seconds, every position re-read from Solana about every 5 minutes)
- **Daily maps and commentary:** [@LiqSense](https://x.com/LiqSense) on X.

## What you get

| | |
|---|---|
| **Liquidation map** | Position size liquidated per price level, ±5/10/20% around price, with running totals. SOL, ETH, BTC. |
| **Closest to liquidation** | The biggest positions within 10% of their level, each linked to its account on Solscan. |
| **Check live on Solana** | One click re-reads those accounts from Solana in your browser and recomputes the levels. Nothing to trust. |
| **Check your own positions** | Paste a wallet and see how far each of its Jupiter positions is from liquidation, read live. |
| **On-chain vs exchanges** | Jupiter's exact open interest next to perp exchange open interest (Data by CoinGecko API). |
| **7-day history** | How much size sits within 5% of liquidation, every 5 minutes. |

## How it works

1. **Read.** `indexer/build.py` scans program `PERPHjGBqRHArX4DySjwM6UJHiR3sWAatqfdBS2qQJu` for Position accounts on the SOL, ETH and BTC custodies. Jupiter keeps closed positions around for reuse (about 900k accounts, only ~5k open), so the scan downloads just 8 bytes per account (`sizeUsd`), keeps the open ones, then fetches those in batches of 100. With an RPC that supports `getProgramAccountsV2` (Helius, Alchemy) later runs only fetch accounts that changed since the last slot.
2. **Decode.** Size, entry, collateral, side and the borrow-fee snapshot come from the raw account bytes (`indexer/jupiter_perps.py`, layout documented in the file).
3. **Compute.** `liq = entry ∓ (collateral − 0.06% close fee − accrued borrow fee − size/500) × entry / size`. Borrow fees accrue on each position's *collateral* custody (the coin for longs, the stablecoin for shorts) and are read live from the custody accounts.
4. **Publish.** A GitHub Action runs the indexer, writes small JSON files, and deploys the static site to GitHub Pages. No server, no database, free to run.

Sanity check, logged on every run: how many longs have an estimated level above price and shorts below it. Positions that far gone would already have been liquidated by Jupiter's keepers, so this should be zero. It was zero on all three markets in our test run on Dec 4.

**Limits.** Levels are estimates: they exclude price impact on close and the small gap between Jupiter's oracle and the CoinGecko price shown. Traders can add collateral or close at any time. Market data, not financial advice.

## Run it yourself

```bash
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

- **Superteam × CoinGecko Long Tail hackathon** (Analytics, data and media).
- **Solana Foundation Perps and Prediction Markets hackathon** (Infrastructure: data, analytics, risk dashboards).

Built during the hackathon (Dec 2026): the on-chain decoder, the borrow-fee-aware liquidation engine, the indexer with incremental updates, the public site, live browser verification and wallet lookup. Before the hackathon LiqSense already published daily exchange-based liquidation maps on X and Telegram; this project adds the on-chain layer.

## Credits

Prices and exchange open interest: **Data by CoinGecko API**. Positions: read from Solana mainnet. Not affiliated with Jupiter.

MIT License.
