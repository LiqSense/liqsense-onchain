"""Accuracy tracker: did positions really get liquidated where we said they would?

Every run, positions that were open last run and are gone now are checked on Solana:
the position account's latest transaction says whether a keeper liquidated it
(its logs carry Jupiter's Liquidate instruction) or the trader closed it. For each
real liquidation we compare our estimated liquidation price with the market price at
that moment (Data by CoinGecko API, 5-minute prices). Standard library only.
"""
import bisect
import statistics
import time

import jupiter_perps as jp

MAX_CHECKS = 25          # transactions looked up per market per run (public RPCs throttle)
KEEP_EVENTS = 400        # rolling history kept in accuracy.json
WINDOW_DAYS = 7


def tx_kind(rpc_url, pubkey):
    """('liquidated' | 'closed' | None, block_time, signature) for a position account."""
    sigs = jp.rpc(rpc_url, "getSignaturesForAddress", [pubkey, {"limit": 1}], timeout=30, retries=2)
    if not sigs:
        return None, None, None
    sig = sigs[0]["signature"]
    tx = jp.rpc(rpc_url, "getTransaction", [sig, {"encoding": "json", "maxSupportedTransactionVersion": 0,
                                                  "commitment": "confirmed"}], timeout=30, retries=2)
    if not tx:
        return None, sigs[0].get("blockTime"), sig
    logs = (tx.get("meta") or {}).get("logMessages") or []
    instr = [l for l in logs if "Instruction:" in l]
    liquidated = any("liquidate" in l.lower() for l in instr)
    return ("liquidated" if liquidated else "closed"), tx.get("blockTime") or sigs[0].get("blockTime"), sig


def price_at(series, t):
    """Nearest price in a [[ms, price], ...] series."""
    if not series:
        return None
    ts = [p[0] / 1000 for p in series]
    i = bisect.bisect_left(ts, t)
    best = min((j for j in (i - 1, i) if 0 <= j < len(series)), key=lambda j: abs(ts[j] - t))
    return series[best][1] if abs(ts[best] - t) < 900 else None


def check_market(rpc_url, coin, prev_rows, current_keys, series, now=None):
    """Events for positions of one market that disappeared since the last run."""
    now = now or time.time()
    gone = [r for r in prev_rows if r[0] not in current_keys and r[6]]
    gone.sort(key=lambda r: -r[4])          # biggest first
    events = []
    for r in gone[:MAX_CHECKS]:
        pubkey, owner, side, entry, size, coll, est_liq = r[0], r[1], r[2], r[3], r[4], r[5], r[6]
        try:
            kind, bt, sig = tx_kind(rpc_url, pubkey)
        except Exception as e:  # noqa: BLE001 - skip this one, try the next
            continue
        if not kind:
            continue
        px = price_at(series, bt or now)
        ev = {"t": bt or int(now), "coin": coin, "pubkey": pubkey, "sig": sig, "side": side, "size": size,
              "est_liq": est_liq, "kind": kind, "price": px}
        if px:
            ev["err_pct"] = round((est_liq / px - 1) * 100, 3)     # >0: our level was above the market at that moment
        events.append(ev)
    return events, len(gone)


def summarize(events):
    cutoff = time.time() - WINDOW_DAYS * 86400
    ev = [e for e in events if e["t"] >= cutoff]
    liq = [e for e in ev if e["kind"] == "liquidated" and e.get("err_pct") is not None]
    errs = [abs(e["err_pct"]) for e in liq]
    out = {"window_days": WINDOW_DAYS, "checked": len(ev), "liquidations": len(liq),
           "closed_by_trader": sum(1 for e in ev if e["kind"] == "closed"),
           "liquidated_usd": round(sum(e["size"] for e in liq))}
    if errs:
        out.update({"median_abs_err_pct": round(statistics.median(errs), 2),
                    "within_1pct": round(sum(1 for x in errs if x <= 1) / len(errs) * 100),
                    "within_2pct": round(sum(1 for x in errs if x <= 2) / len(errs) * 100)})
    return out
