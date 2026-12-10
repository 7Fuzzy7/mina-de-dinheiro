import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scanner"))
import scan_apify_store as s  # noqa: E402


def actor(users30, rating=0, price=0.001):
    return {
        "stats": {"totalUsers30Days": users30, "actorReviewRating": rating},
        "currentPricingInfo": {"pricingPerEvent": {"actorChargeEvents": {
            "r": {"isPrimaryEvent": True, "eventPriceUsd": price}}}},
    }


class ScannerTest(unittest.TestCase):
    def test_summary_scores_low_competition_higher(self):
        crowded = s.summarize("a", [actor(10)] * 9)
        open_ = s.summarize("b", [actor(45), actor(45)])
        self.assertGreater(open_["pontuacao"], crowded["pontuacao"])

    def test_weak_leader_gets_bonus(self):
        weak = s.summarize("a", [actor(50, rating=3.2)])
        strong = s.summarize("b", [actor(50, rating=4.8)])
        self.assertGreater(weak["pontuacao"], strong["pontuacao"])

    def test_tiered_price(self):
        item = {"currentPricingInfo": {"pricingPerEvent": {"actorChargeEvents": {"x": {
            "isPrimaryEvent": True, "eventTieredPricingUsd": {"FREE": {"tieredEventPriceUsd": 0.002}}}}}}}
        self.assertEqual(s.price_per_result(item), 0.002)

    def test_pagination_and_output(self):
        pages = {0: [actor(1)] * 100, 100: [actor(2)] * 5}
        fake = lambda term, offset: {"items": pages.get(offset, [])}  # noqa: E731
        with tempfile.TemporaryDirectory() as d:
            terms = pathlib.Path(d) / "t.txt"
            terms.write_text("# c\nx\n", encoding="utf-8")
            rows = s.main(terms, fetcher=fake, out_dir=d)
            self.assertEqual(rows[0]["concorrentes"], 105)
            self.assertTrue((pathlib.Path(d) / "ranking.md").exists())

    def test_error_does_not_stop_scan(self):
        def boom(term, offset):
            raise RuntimeError("rede")
        with tempfile.TemporaryDirectory() as d:
            terms = pathlib.Path(d) / "t.txt"
            terms.write_text("x\ny\n", encoding="utf-8")
            rows = s.main(terms, fetcher=boom, out_dir=d)
            self.assertEqual(len(rows), 2)


if __name__ == "__main__":
    unittest.main()
