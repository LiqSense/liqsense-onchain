import base64
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "indexer"))
import jupiter_perps as jp  # noqa: E402


FIXTURE = os.path.join(HERE, "fixture_sol_positions.json")


class DecodeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.accounts = []
        if os.path.exists(FIXTURE):   # real mainnet accounts; optional so a fresh clone still runs the math tests
            with open(FIXTURE) as f:
                cls.accounts = json.load(f)["accounts"]

    def setUp(self):
        if not self.accounts and self._testMethodName not in ("test_discriminator", "test_formula", "test_borrow_fee"):
            self.skipTest("fixture_sol_positions.json not present")

    def test_discriminator(self):
        self.assertEqual(jp.DISC_B58, "VZMoMoKgZQb")

    def test_real_accounts_decode(self):
        ps = [jp.decode_position(k, base64.b64decode(b)) for k, b in self.accounts]
        self.assertTrue(all(ps), "every fixture account is an open position")
        for p in ps:
            self.assertEqual(p["custody"], jp.CUSTODY["SOL"])
            self.assertIn(p["side"], ("long", "short"))
            self.assertGreater(p["size_usd"], 0)
            self.assertGreater(p["entry"], 1)

    def test_liquidation_side(self):
        ps = jp.enrich([jp.decode_position(k, base64.b64decode(b)) for k, b in self.accounts], {})
        for p in ps:
            if p["collateral_usd"] > p["size_usd"] / jp.MAX_LEVERAGE * 2:
                if p["side"] == "long":
                    self.assertLess(p["liq"], p["entry"])
                else:
                    self.assertGreater(p["liq"], p["entry"])

    def test_formula(self):
        # $1,000 long at 100 with $100 collateral (10x), no borrow fee:
        # buffer = (100 - 0.6 - 2) / 1000 = 0.0974 -> liq = 90.26
        p = {"side": "long", "entry": 100.0, "size_usd": 1000.0, "collateral_usd": 100.0}
        self.assertAlmostEqual(jp.liq_price(p), 90.26, places=6)
        p["side"] = "short"
        self.assertAlmostEqual(jp.liq_price(p), 109.74, places=6)
        # accrued borrow fee pulls the level toward price
        self.assertLess(jp.liq_price(p, fee=10.0), 109.74)

    def test_borrow_fee(self):
        p = {"interest_snap": 1_000_000_000, "size_usd": 1000.0}
        self.assertAlmostEqual(jp.borrow_fee(p, 1_005_000_000), 5.0)
        self.assertEqual(jp.borrow_fee(p, None), 0.0)

    def test_closed_account_is_skipped(self):
        k, b = self.accounts[0]
        raw = bytearray(base64.b64decode(b))
        raw[161:169] = b"\0" * 8   # sizeUsd = 0 -> closed
        self.assertIsNone(jp.decode_position(k, bytes(raw)))

    def test_buckets_and_summary(self):
        ps = jp.enrich([jp.decode_position(k, base64.b64decode(b)) for k, b in self.accounts], {})
        rows = jp.liq_buckets(ps, 67.0, width=0.5, buckets=50)
        self.assertEqual(len(rows), 50)
        s = jp.summary(ps, 67.0)
        self.assertEqual(s["open"], len(ps))


if __name__ == "__main__":
    unittest.main()
