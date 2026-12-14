"""Build the public data files for the LiqSense on-chain liquidation map.

    python indexer/build.py                # writes site/data/*.json

Environment (all optional):
    RPC_URL             Solana RPC. Default: the public mainnet endpoint.
    RPC_V2=1            The RPC supports getProgramAccountsV2 (Helius, Alchemy): enables cheap
                        incremental updates (only accounts changed since the last run).
    COINGECKO_API_KEY   CoinGecko key. Without it the public CoinGecko API is used.
    COINGECKO_PLAN      "pro" (default, Pro/Analyst keys) or "demo" (free Demo keys).
    PREV_URL            Base URL of the live site (e.g. https://you.github.io/liqsense-onchain/data/)
                        so a fresh CI runner can continue from the last state and history.
    OUT                 Output folder. Default: site/data
    COINS               Default: SOL,ETH,BTC

Never commit keys. In GitHub Actions they live in repository secrets.
"""
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jupiter_perps as jp  # noqa: E402
import accuracy as acc  # noqa: E402
import estimate as est  # noqa: E402  (Estimated vs exact, new for Long Tail)

RPC_URL = os.environ.get("RPC_URL") or "https://api.mainnet-beta.solana.com"
RPC_V2 = os.environ.get("RPC_V2") == "1"
CG_KEY = os.environ.get("COINGECKO_API_KEY", "").strip()
CG_PLAN = os.environ.get("COINGECKO_PLAN", "pro").strip().lower()   # "pro" (Analyst/Pro keys) or "demo"
PREV_URL = os.environ.get("PREV_URL", "").rstrip("/")
OUT = os.environ.get("OUT") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "data")
COINS = [c.strip().upper() for c in os.environ.get("COINS", "SOL,ETH,BTC").split(",") if c.strip()]
FULL_RESCAN_EVERY = 6 * 3600     # incremental mode still re-checks everything every 6 hours
HISTORY_DAYS = 7


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------- CoinGecko ----------

def coingecko(path):
    pro = bool(CG_KEY) and CG_PLAN != "demo"
    base = "https://pro-api.coingecko.com/api/v3" if pro else "https://api.coingecko.com/api/v3"
    headers = {"Accept": "application/json", "User-Agent": "liqsense-onchain/1.0"}
    if CG_KEY:
        headers["x-cg-pro-api-key" if pro else "x-cg-demo-api-key"] = CG_KEY
    with urllib.request.urlopen(urllib.request.Request(base + path, headers=headers), timeout=60) as r:
        return json.loads(r.read())


def prices():
    ids = ",".join(jp.COINGECKO_ID[c] for c in COINS)
    d = coingecko(f"/simple/price?ids={ids}&vs_currencies=usd&include_24hr_change=true&include_24hr_vol=true")
    return {c: {"price": d[jp.COINGECKO_ID[c]]["usd"],
                "change24h": d[jp.COINGECKO_ID[c]].get("usd_24h_change"),
                "vol24h": d[jp.COINGECKO_ID[c]].get("usd_24h_vol")} for c in COINS}


def price_series(coin, since):
    """5-minute prices since a time, for matching liquidations to the market price (Data by CoinGecko API)."""
    d = coingecko(f"/coins/{jp.COINGECKO_ID[coin]}/market_chart/range?vs_currency=usd&from={int(since)}&to={int(time.time())}")
    return d.get("prices") or []


def derivatives():
    """Every perp ticker CoinGecko tracks: open interest, funding, basis per exchange."""
    try:
        return coingecko("/derivatives")
    except Exception as e:  # noqa: BLE001 - optional context, never fatal
        log("derivatives unavailable:", e)
        return []


def hourly_chart(coin):
    """7 days of hourly prices and volumes: where an exchange-style model assumes positions were opened."""
    try:
        return coingecko(f"/coins/{jp.COINGECKO_ID[coin]}/market_chart?vs_currency=usd&days=7")
    except Exception as e:  # noqa: BLE001
        log(f"{coin}: market chart unavailable:", e)
        return None


def exchange_oi(rows):
    """Perp open interest on exchanges per coin, from CoinGecko's derivatives tickers."""
    if not rows:
        return {}
    out = {}
    for c in COINS:
        perps = [r for r in rows if str(r.get("index_id", "")).upper() == c and
                 str(r.get("contract_type", "")).lower() == "perpetual" and r.get("open_interest")]
        by_ex = {}
        for r in perps:
            by_ex[r["market"]] = by_ex.get(r["market"], 0) + float(r["open_interest"])
        top = sorted(by_ex.items(), key=lambda x: -x[1])
        jup = [v for k, v in by_ex.items() if "jupiter" in k.lower()]
        top = [t for t in top if "jupiter" not in t[0].lower()]
        out[c] = {"total_usd": round(sum(v for _, v in top)), "exchanges": len(top),
                  "top": [[k, round(v)] for k, v in top[:8]],
                  "coingecko_jupiter_oi": round(jup[0]) if jup else None}
    return out


# ---------- state ----------

def load_prev(name):
    path = os.path.join(OUT, name)
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    if PREV_URL:
        try:
            with urllib.request.urlopen(f"{PREV_URL}/{name}?t={int(time.time())}", timeout=60) as r:
                return json.loads(r.read())
        except Exception as e:  # noqa: BLE001 - first run, or site not up yet
            log(f"no previous {name}:", e)
    return None


def write(name, obj):
    os.makedirs(OUT, exist_ok=True)
    tmp = os.path.join(OUT, name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(obj, f, separators=(",", ":"))
    os.replace(tmp, os.path.join(OUT, name))


def to_rows(positions):
    """Compact form for the browser (and the state for the next incremental run)."""
    return [[p["pubkey"], p["owner"], "L" if p["side"] == "long" else "S", round(p["entry"], 6),
             round(p["size_usd"], 2), round(p["collateral_usd"], 2), round(p["liq"], 6) if p["liq"] else None,
             round(p["borrow_fee"], 2), p["opened"], str(p["interest_snap"]), p["coll_custody"], p["updated"]]
            for p in positions]


def from_rows(rows):
    return {r[0]: {"pubkey": r[0], "owner": r[1], "side": "long" if r[2] == "L" else "short", "entry": r[3],
                   "size_usd": r[4], "collateral_usd": r[5], "opened": r[8], "interest_snap": int(r[9]),
                   "coll_custody": r[10], "updated": r[11] if len(r) > 11 else r[8]} for r in rows}


def collect(coin, prev):
    """Open positions for one market: incremental when possible, full scan otherwise."""
    slot = jp.rpc(RPC_URL, "getSlot", [{"commitment": "confirmed"}])
    if RPC_V2 and prev and prev.get("slot") and time.time() - prev.get("full_scan_at", 0) < FULL_RESCAN_EVERY:
        state = from_rows(prev["positions"])
        changed, seen = jp.scan_v2(RPC_URL, coin, changed_since=prev["slot"] - 150)
        for k, raw in changed.items():
            p = jp.decode_position(k, raw)
            if p and p["custody"] == jp.CUSTODY[coin]:
                state[k] = p
            else:
                state.pop(k, None)
        log(f"{coin}: incremental, {len(changed)} changed accounts")
        return list(state.values()), slot, "incremental", prev.get("full_scan_at"), prev.get("accounts_total")
    keys, total = jp.scan_open_keys(RPC_URL, coin)
    raws = jp.get_multiple(RPC_URL, keys)
    positions = [p for p in (jp.decode_position(k, v) for k, v in raws.items()) if p and p["custody"] == jp.CUSTODY[coin]]
    log(f"{coin}: full scan, {total} position accounts, {len(positions)} open")
    return positions, slot, "full", int(time.time()), total


def main():
    t0 = time.time()
    px = prices()
    rows = derivatives()
    cex = exchange_oi(rows)
    latest = {"updated": int(time.time()), "program": jp.PROGRAM, "coins": {},
              "credits": "Prices, exchange open interest, funding and hourly volume: Data by CoinGecko API. Positions: read from Solana."}
    hist = load_prev("history.json") or {"rows": []}
    accuracy = load_prev("accuracy.json") or {"events": []}
    seed = os.path.join(os.path.dirname(os.path.abspath(__file__)), "accuracy_seed.json")
    if os.path.exists(seed):   # merge the seed history once, by signature
        have = {e["sig"] for e in accuracy.get("events", [])}
        accuracy["events"] = sorted([e for e in json.load(open(seed))["events"] if e["sig"] not in have]
                                    + accuracy.get("events", []), key=lambda e: e["t"])
    new_events = []
    point = {"t": int(time.time())}
    for coin in COINS:
        prev = load_prev(f"positions_{coin}.json")
        positions, slot, mode, full_at, total = collect(coin, prev)
        if prev and prev.get("positions"):
            try:   # which positions vanished since last run, and were they liquidated where we said?
                series = price_series(coin, prev.get("updated", time.time() - 3600) - 600)
                ev, gone = acc.check_market(RPC_URL, coin, prev["positions"], {p["pubkey"] for p in positions}, series)
                new_events += ev
                log(f"{coin}: {gone} positions gone, checked {len(ev)}, {sum(1 for e in ev if e['kind'] == 'liquidated')} liquidated")
            except Exception as e:  # noqa: BLE001 - accuracy is a bonus, never block the map
                log(f"{coin}: accuracy check skipped:", e)
        rates = jp.fetch_custody_rates(RPC_URL, {p["coll_custody"] for p in positions})
        jp.enrich(positions, rates)
        price = px[coin]["price"]
        positions.sort(key=lambda p: -p["size_usd"])
        s = jp.summary(positions, price)
        # sanity check: a position far past its level would already have been liquidated by Jupiter's keepers
        log(f"{coin}: {s['open']} open, sanity: {s['longs_past_liq']} longs / {s['shorts_past_liq']} shorts past their level")
        write(f"positions_{coin}.json", {"coin": coin, "slot": slot, "updated": int(time.time()), "mode": mode,
                                         "full_scan_at": full_at, "accounts_total": total, "price": price,
                                         "custody": jp.CUSTODY[coin], "positions": to_rows(positions)})
        latest["coins"][coin] = {**px[coin], "slot": slot, "mode": mode, "summary": s, "exchanges": cex.get(coin)}
        try:   # Estimated vs exact: the exchange-style guess (CoinGecko data) next to the map read from Solana
            latest["coins"][coin]["estimate"] = est.build(hourly_chart(coin), positions, price,
                                                          (cex.get(coin) or {}).get("total_usd"), rows, coin)
        except Exception as e:  # noqa: BLE001 - a bonus view, never block the map
            log(f"{coin}: estimate skipped:", e)
        point[coin] = [price, s["long_usd"], s["short_usd"], s["longs_liq_within_5pct"], s["shorts_liq_within_5pct"], s["open"]]
    hist["rows"] = [r for r in hist["rows"] if r["t"] > time.time() - HISTORY_DAYS * 86400] + [point]
    hist["fields"] = ["price", "long_usd", "short_usd", "longs_liq_within_5pct", "shorts_liq_within_5pct", "open"]
    write("history.json", hist)
    seen = {e["sig"] for e in accuracy.get("events", [])}
    events = (accuracy.get("events", []) + [e for e in new_events if e["sig"] not in seen])[-acc.KEEP_EVENTS:]
    write("accuracy.json", {"updated": int(time.time()), "summary": acc.summarize(events),
                            "by_coin": {c: acc.summarize([e for e in events if e["coin"] == c]) for c in COINS},
                            "events": events})
    write("latest.json", latest)
    log(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
