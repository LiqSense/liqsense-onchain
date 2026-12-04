"""Jupiter Perps on Solana: decode open positions straight from the chain and estimate where they get liquidated.

Standard library only. MIT licensed.

Every Jupiter Perps trade lives in a `Position` account owned by program
PERPHjGBqRHArX4DySjwM6UJHiR3sWAatqfdBS2qQJu. Nothing here comes from an exchange API or a
model: the sizes, entries and collateral are the bytes on Solana. The liquidation price is
computed with the formula from Jupiter's docs, including the borrow fees each position has
accrued so far.
"""
import base64
import gzip
import hashlib
import json
import struct
import time
import urllib.request

PROGRAM = "PERPHjGBqRHArX4DySjwM6UJHiR3sWAatqfdBS2qQJu"
CUSTODY = {  # the market a position trades
    "SOL": "7xS2gz2bTp3fwCC7knJvUWTEU9Tycczu6VhJYKgi1wdz",
    "ETH": "AQCGyheWPLeo6Qp9WpYS9m3Qj479t7R636N9ey1rEjEn",
    "BTC": "5Pv3gM9JrFFH883SWAhvJC9RPYmo8UNxuFtv5bMMALkm",
}
COINGECKO_ID = {"SOL": "solana", "ETH": "ethereum", "BTC": "bitcoin"}

# Position account layout (216 bytes, Anchor):
#   0 discriminator[8] | 8 owner | 40 pool | 72 custody | 104 collateralCustody
#   136 openTime i64 | 144 updateTime i64 | 152 side u8 (1 long, 2 short) | 153 price u64
#   161 sizeUsd u64 | 169 collateralUsd u64 | 177 realisedPnlUsd i64 | 185 cumulativeInterestSnapshot u128
POSITION_SIZE = 216
OFF_CUSTODY = 72
OFF_SIZE = 161
SLICE_LEN = 201          # bytes 0..200 hold every field we use
USD = 1e6                # USD amounts carry 6 decimals
CLOSE_FEE = 0.0006       # 0.06% base close fee
MAX_LEVERAGE = 500.0     # protocol max leverage sets the maintenance margin (size / 500)
RATE_POWER = 1e9         # scale of cumulativeInterestRate
CUSTODY_OFF_MINT = 40
CUSTODY_OFF_CUM_RATE = 262

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58encode(b):
    n = int.from_bytes(b, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    return "1" * (len(b) - len(b.lstrip(b"\0"))) + out


def discriminator(name="Position"):
    return hashlib.sha256(f"account:{name}".encode()).digest()[:8]


DISC_B58 = b58encode(discriminator())


# ---------- decoding ----------

def decode_position(pubkey, raw):
    """raw = account bytes 0..200 (or the full 216). Returns a dict, or None if closed / not a position."""
    if len(raw) < SLICE_LEN or raw[:8] != discriminator():
        return None
    open_t, upd_t, side, price, size, coll, pnl = struct.unpack_from("<qqBQQQq", raw, 136)
    lo, hi = struct.unpack_from("<QQ", raw, 185)
    if size == 0 or side not in (1, 2):
        return None
    return {
        "pubkey": pubkey,
        "owner": b58encode(raw[8:40]),
        "custody": b58encode(raw[72:104]),
        "coll_custody": b58encode(raw[104:136]),
        "opened": open_t,
        "updated": upd_t,
        "side": "long" if side == 1 else "short",
        "entry": price / USD,
        "size_usd": size / USD,
        "collateral_usd": coll / USD,
        "interest_snap": lo + (hi << 64),
    }


def decode_custody(raw):
    lo, hi = struct.unpack_from("<QQ", raw, CUSTODY_OFF_CUM_RATE)
    return {"mint": b58encode(raw[CUSTODY_OFF_MINT:CUSTODY_OFF_MINT + 32]), "cum_rate": lo + (hi << 64)}


def borrow_fee(p, cum_rate):
    """Borrow fee accrued since the position's snapshot. It accrues on the COLLATERAL custody
    (longs: the coin itself, shorts: the stablecoin)."""
    if cum_rate is None or cum_rate < p["interest_snap"]:
        return 0.0
    return (cum_rate - p["interest_snap"]) * p["size_usd"] / RATE_POWER


def liq_price(p, fee=0.0):
    """Jupiter docs: liq = entry -/+ (collateral - close fee - borrow fee - size/maxLev) * entry / size.
    Estimate: ignores price impact on close and the oracle/mark difference."""
    size, coll, entry = p["size_usd"], p["collateral_usd"], p["entry"]
    if size <= 0 or entry <= 0:
        return None
    buffer = (coll - size * CLOSE_FEE - fee - size / MAX_LEVERAGE) / size
    return entry * (1 - buffer) if p["side"] == "long" else entry * (1 + buffer)


# ---------- RPC ----------

def rpc(url, method, params, timeout=90, retries=3):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, body, {"Content-Type": "application/json", "Accept-Encoding": "gzip",
                                                     "User-Agent": "liqsense-onchain/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                if r.headers.get("Content-Encoding", "").lower() == "gzip" or data[:2] == b"\x1f\x8b":
                    data = gzip.decompress(data)   # account lists compress ~10x
                d = json.loads(data)
            if "error" in d:
                raise RuntimeError(str(d["error"])[:300])
            return d["result"]
        except Exception as e:  # noqa: BLE001 - public RPCs throttle; back off and retry
            last = e
            time.sleep(2 * (i + 1))
    raise last


def _filters(coin):
    return [{"dataSize": POSITION_SIZE},
            {"memcmp": {"offset": 0, "bytes": DISC_B58}},
            {"memcmp": {"offset": OFF_CUSTODY, "bytes": CUSTODY[coin]}}]


def get_multiple(url, keys, length=SLICE_LEN, offset=0):
    """{pubkey: bytes} for up to any number of accounts, 100 per call."""
    out = {}
    for i in range(0, len(keys), 100):
        chunk = keys[i:i + 100]
        res = rpc(url, "getMultipleAccounts",
                  [chunk, {"encoding": "base64", "dataSlice": {"offset": offset, "length": length}}])
        for k, v in zip(chunk, res["value"]):
            if v:
                out[k] = base64.b64decode(v["data"][0])
    return out


def scan_open_keys(url, coin):
    """Full scan: every position account for the market, but only 8 bytes each (sizeUsd), so the
    download stays small. Most accounts are closed (size 0) and are kept by Jupiter for reuse."""
    res = rpc(url, "getProgramAccounts",
              [PROGRAM, {"encoding": "base64", "filters": _filters(coin),
                         "dataSlice": {"offset": OFF_SIZE, "length": 8}}], timeout=180)
    keys = []
    for a in res:
        if struct.unpack("<Q", base64.b64decode(a["account"]["data"][0]))[0] > 0:
            keys.append(a["pubkey"])
    return keys, len(res)


def scan_v2(url, coin, changed_since=None):
    """Helius/Alchemy getProgramAccountsV2: paginated, and with changed_since only accounts that
    changed since that slot. Returns ({pubkey: bytes 0..200}, total_seen)."""
    out, key, seen = {}, None, 0
    while True:
        cfg = {"encoding": "base64", "filters": _filters(coin), "limit": 10000,
               "dataSlice": {"offset": 0, "length": SLICE_LEN}}
        if key:
            cfg["paginationKey"] = key
        if changed_since:
            cfg["changedSinceSlot"] = changed_since
        res = rpc(url, "getProgramAccountsV2", [PROGRAM, cfg], timeout=180)
        accts = res.get("accounts", []) if isinstance(res, dict) else res
        for a in accts:
            out[a["pubkey"]] = base64.b64decode(a["account"]["data"][0])
        seen += len(accts)
        key = res.get("paginationKey") if isinstance(res, dict) else None
        if not key or not accts:
            return out, seen


def fetch_custody_rates(url, custodies):
    raws = get_multiple(url, sorted(custodies), length=300)
    return {k: decode_custody(v)["cum_rate"] for k, v in raws.items()}


def enrich(positions, rates):
    """Add borrow fee, liquidation price and leverage to decoded positions."""
    for p in positions:
        fee = borrow_fee(p, rates.get(p["coll_custody"]))
        p["borrow_fee"] = fee
        p["liq"] = liq_price(p, fee)
        p["leverage"] = p["size_usd"] / p["collateral_usd"] if p["collateral_usd"] > 0 else None
    return positions


def liq_buckets(positions, price, width=0.20, buckets=80):
    """Dollar size that gets liquidated per price bucket within +/- width of price."""
    lo, hi = price * (1 - width), price * (1 + width)
    step = (hi - lo) / buckets
    rows = [{"px": round(lo + step * (i + 0.5), 6), "long_usd": 0.0, "short_usd": 0.0} for i in range(buckets)]
    for p in positions:
        lp = p.get("liq")
        if lp is None or not (lo <= lp < hi):
            continue
        rows[min(buckets - 1, int((lp - lo) / step))][p["side"] + "_usd"] += p["size_usd"]
    return rows


def summary(positions, price):
    longs = [p for p in positions if p["side"] == "long"]
    shorts = [p for p in positions if p["side"] == "short"]

    def within(ps, pct, below):
        return sum(p["size_usd"] for p in ps if p.get("liq") and
                   ((price * (1 - pct) <= p["liq"] < price) if below else (price < p["liq"] <= price * (1 + pct))))
    return {
        "open": len(positions),
        "long_usd": round(sum(p["size_usd"] for p in longs)),
        "short_usd": round(sum(p["size_usd"] for p in shorts)),
        "long_collateral_usd": round(sum(p["collateral_usd"] for p in longs)),
        "short_collateral_usd": round(sum(p["collateral_usd"] for p in shorts)),
        "longs_liq_within_2pct": round(within(longs, 0.02, True)),
        "longs_liq_within_5pct": round(within(longs, 0.05, True)),
        "longs_liq_within_10pct": round(within(longs, 0.10, True)),
        "shorts_liq_within_2pct": round(within(shorts, 0.02, False)),
        "shorts_liq_within_5pct": round(within(shorts, 0.05, False)),
        "shorts_liq_within_10pct": round(within(shorts, 0.10, False)),
        "longs_past_liq": sum(1 for p in longs if p.get("liq") and p["liq"] >= price),
        "shorts_past_liq": sum(1 for p in shorts if p.get("liq") and p["liq"] <= price),
    }
