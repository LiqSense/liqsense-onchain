"""Estimated vs exact: what an exchange-style liquidation map gets wrong. New for Long Tail, built Dec 14-15 2026.

Exchange liquidation maps can't see positions. They take open interest, assume a mix of leverage and assume people
entered where volume traded, then draw where those guessed positions would be liquidated. This module rebuilds that
standard estimate from CoinGecko data and puts it next to the exact map read from Solana:

- CoinGecko `/derivatives`: perp open interest on every exchange (the size being spread) and funding rates.
- CoinGecko `/coins/{id}/market_chart?days=7`: hourly prices and volumes (where the guessed positions were opened).

The comparison answers one question a trader cares about: if you only had the estimate, where would you be wrong?
Standard library only. MIT licensed.
"""
import statistics
import time

# The assumptions are the method: shown on the site so anyone can disagree with them.
LEVERAGE_MIX = [(5, 0.10), (10, 0.25), (20, 0.25), (25, 0.15), (50, 0.15), (100, 0.10)]
MAINTENANCE = 0.005          # maintenance margin used by most exchanges for majors
HALF_LIFE_H = 48             # older entries count less: positions get closed over time
WIDTH = 0.20                 # compare within ±20% of price
BUCKETS = 40                 # 1% per bucket


def entries_from_chart(chart, now=None):
    """(price, weight) per hour from CoinGecko market_chart: weight = volume traded that hour, decayed with age."""
    now = now or time.time()
    vols = {int(t // 3_600_000): v for t, v in chart.get("total_volumes") or []}
    out = []
    for t, p in chart.get("prices") or []:
        v = vols.get(int(t // 3_600_000)) or 0
        age_h = max(0.0, (now - t / 1000) / 3600)
        if p and v:
            out.append((float(p), float(v) * 0.5 ** (age_h / HALF_LIFE_H)))
    tot = sum(w for _, w in out) or 1.0
    return [(p, w / tot) for p, w in out]


def _grid(price):
    lo, hi = price * (1 - WIDTH), price * (1 + WIDTH)
    return lo, hi, (hi - lo) / BUCKETS


def _put(b, lo, step, level, side, size):
    k = int((level - lo) // step)
    if 0 <= k < BUCKETS:
        b[k][side] += size


def estimated_buckets(entries, price, oi_usd):
    """Where an OI-based model says longs (L) and shorts (S) get liquidated. Exchange OI has a long and a short side
    for every contract, so each side gets the full OI. Guessed positions already past their level are dropped
    (they would have been liquidated already), which is how these maps 'clear' after a move."""
    lo, hi, step = _grid(price)
    b = [{"L": 0.0, "S": 0.0} for _ in range(BUCKETS)]
    for entry, w in entries:
        for lev, f in LEVERAGE_MIX:
            size = oi_usd * w * f
            long_liq = entry * (1 - 1 / lev + MAINTENANCE)
            short_liq = entry * (1 + 1 / lev - MAINTENANCE)
            if long_liq < price:
                _put(b, lo, step, long_liq, "L", size)
            if short_liq > price:
                _put(b, lo, step, short_liq, "S", size)
    return b


def exact_buckets(positions, price):
    lo, hi, step = _grid(price)
    b = [{"L": 0.0, "S": 0.0} for _ in range(BUCKETS)]
    for p in positions:
        if p.get("liq"):
            _put(b, lo, step, p["liq"], "L" if p["side"] == "long" else "S", p["size_usd"])
    return b


def _shares(b, side):
    tot = sum(x[side] for x in b)
    return [x[side] / tot if tot else 0.0 for x in b]


def compare(est, exact, price):
    """Same-scale comparison: each map's share of its own side per 1% bucket."""
    lo, hi, step = _grid(price)
    mid = [lo + step * (i + 0.5) for i in range(BUCKETS)]
    out = {"buckets": [], "sides": {}}
    for side, below in (("L", True), ("S", False)):
        e, x = _shares(est, side), _shares(exact, side)
        near = [i for i in range(BUCKETS) if (mid[i] < price if below else mid[i] > price) and abs(mid[i] / price - 1) <= 0.05]
        top_e = max(range(BUCKETS), key=lambda i: e[i])
        top_x = max(range(BUCKETS), key=lambda i: x[i])
        miss = max(range(BUCKETS), key=lambda i: e[i] - x[i])         # estimate says heavy, the chain says not
        hidden = max(range(BUCKETS), key=lambda i: x[i] - e[i])       # the chain says heavy, the estimate missed it
        out["sides"][side] = {
            "overlap": round(sum(min(a, c) for a, c in zip(e, x)) * 100, 1),        # % of the map both agree on
            "near5_est": round(sum(e[i] for i in near) * 100, 1),
            "near5_exact": round(sum(x[i] for i in near) * 100, 1),
            "top_est": round(mid[top_e], 4), "top_exact": round(mid[top_x], 4),
            "miss_px": round(mid[miss], 4), "miss_est": round(e[miss] * 100, 1), "miss_exact": round(x[miss] * 100, 1),
            "hidden_px": round(mid[hidden], 4), "hidden_est": round(e[hidden] * 100, 1), "hidden_exact": round(x[hidden] * 100, 1),
            "exact_usd": round(sum(c[side] for c in exact)),
        }
    eL, eS, xL, xS = _shares(est, "L"), _shares(est, "S"), _shares(exact, "L"), _shares(exact, "S")
    out["buckets"] = [[round(mid[i], 4), round(eL[i] * 100, 2), round(eS[i] * 100, 2), round(xL[i] * 100, 2), round(xS[i] * 100, 2)]
                      for i in range(BUCKETS)]
    return out


def funding(rows, coin):
    """Perp funding across exchanges for one coin (CoinGecko /derivatives), weighted by open interest."""
    perps = [r for r in rows if str(r.get("index_id", "")).upper() == coin and str(r.get("contract_type", "")).lower() == "perpetual"
             and r.get("funding_rate") is not None and r.get("open_interest")]
    if not perps:
        return None
    oi = sum(float(r["open_interest"]) for r in perps)
    rates = [float(r["funding_rate"]) for r in perps]
    w = sum(float(r["funding_rate"]) * float(r["open_interest"]) for r in perps) / oi if oi else None
    basis = [float(r["basis"]) for r in perps if r.get("basis") is not None]
    return {"venues": len(perps), "oi_weighted": round(w, 5) if w is not None else None, "median": round(statistics.median(rates), 5),
            "positive": sum(1 for x in rates if x > 0), "negative": sum(1 for x in rates if x < 0),
            "basis_median": round(statistics.median(basis), 4) if basis else None}


def build(chart, positions, price, oi_usd, rows, coin):
    if not oi_usd or not chart:
        return None
    entries = entries_from_chart(chart)
    if not entries:
        return None
    res = compare(estimated_buckets(entries, price, oi_usd), exact_buckets(positions, price), price)
    res.update(price=price, oi_usd=round(oi_usd), funding=funding(rows, coin), updated=int(time.time()),
               method={"leverage_mix": LEVERAGE_MIX, "maintenance": MAINTENANCE, "half_life_h": HALF_LIFE_H, "entries": len(entries)})
    return res
