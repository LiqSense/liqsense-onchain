import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "indexer"))
import estimate as est  # noqa: E402


class EstimateTest(unittest.TestCase):
    def test_entries_are_volume_weighted_and_sum_to_one(self):
        now = 1_800_000_000
        chart = {"prices": [[(now - 7200) * 1000, 100.0], [(now - 3600) * 1000, 110.0]],
                 "total_volumes": [[(now - 7200) * 1000, 1.0], [(now - 3600) * 1000, 3.0]]}
        e = est.entries_from_chart(chart, now)
        self.assertAlmostEqual(sum(w for _, w in e), 1.0)
        self.assertGreater(e[1][1], e[0][1])

    def test_long_and_short_levels_land_on_the_right_side(self):
        b = est.estimated_buckets([(100.0, 1.0)], 100.0, 1_000_000)
        lo, hi, step = est._grid(100.0)
        mid = [lo + step * (i + .5) for i in range(est.BUCKETS)]
        self.assertTrue(all(x["L"] == 0 for x, m in zip(b, mid) if m > 100))
        self.assertTrue(all(x["S"] == 0 for x, m in zip(b, mid) if m < 100))
        # 10x long from 100 is liquidated near 90.5
        k = int((100 * (1 - 1 / 10 + est.MAINTENANCE) - lo) // step)
        self.assertGreater(b[k]["L"], 0)

    def test_identical_maps_overlap_fully(self):
        pos = [{"liq": 95.0, "side": "long", "size_usd": 10}, {"liq": 106.0, "side": "short", "size_usd": 5}]
        ex = est.exact_buckets(pos, 100.0)
        r = est.compare(ex, ex, 100.0)
        self.assertEqual(r["sides"]["L"]["overlap"], 100.0)
        self.assertEqual(r["sides"]["S"]["overlap"], 100.0)

    def test_funding_is_open_interest_weighted(self):
        rows = [{"index_id": "SOL", "contract_type": "perpetual", "funding_rate": 0.01, "open_interest": 300, "basis": 0.1},
                {"index_id": "SOL", "contract_type": "perpetual", "funding_rate": -0.01, "open_interest": 100, "basis": -0.1}]
        f = est.funding(rows, "SOL")
        self.assertAlmostEqual(f["oi_weighted"], 0.005)
        self.assertEqual((f["positive"], f["negative"], f["venues"]), (1, 1, 2))


if __name__ == "__main__":
    unittest.main()
