import gzip
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "intel"))

import analyze  # noqa: E402


def actor(slug, u30, cats=("DEVELOPER_TOOLS",), title=None, price=0.002):
    return {"slug": slug, "username": slug.split("/")[0], "title": title or slug.split("/")[1],
            "categories": list(cats), "users_30d": u30, "users_90d": u30 * 3,
            "primary_price_usd": price, "rating": None, "reviews": 0, "pricing_model": "PAY_PER_EVENT"}


class InScopeTest(unittest.TestCase):
    def test_excludes_social_people_and_ecommerce(self):
        self.assertTrue(analyze.in_scope(actor("a/pdf-tool", 50)))
        self.assertFalse(analyze.in_scope(actor("a/x", 50, cats=("SOCIAL_MEDIA",))))
        self.assertFalse(analyze.in_scope(actor("a/x", 50, cats=("LEAD_ENRICHMENT_AND_VALIDATION",))))
        self.assertFalse(analyze.in_scope(actor("a/bulk-email-verifier", 50)))
        self.assertFalse(analyze.in_scope(actor("a/x", 50, title="Amazon Price Tracker")))

    def test_interface_is_not_face_search(self):
        self.assertTrue(analyze.in_scope(actor("a/x", 50, title="Web Interface Checker")))


class RisingTest(unittest.TestCase):
    def test_ranks_by_gain_and_applies_thresholds(self):
        past = [actor("a/grow", 100), actor("a/flat", 100), actor("a/fall", 100), actor("a/social", 10, cats=("TIKTOK",))]
        now = [actor("a/grow", 160), actor("a/flat", 110), actor("a/fall", 80), actor("a/new", 40),
               actor("a/tiny", 20), actor("a/social", 500, cats=("TIKTOK",))]
        rows = analyze.rising_in_scope(now, past)
        self.assertEqual([r["slug"] for r in rows], ["a/grow", "a/new"])
        self.assertEqual(rows[0]["gain"], 60)
        self.assertEqual(rows[0]["users_30d_before"], 100)
        self.assertIsNone(rows[1]["users_30d_before"])


class SnapshotNearTest(unittest.TestCase):
    def test_picks_latest_at_least_14_days_back(self):
        with tempfile.TemporaryDirectory() as d:
            for day in ("2026-12-10", "2026-12-18", "2026-12-19", "2026-12-30", "2027-01-02"):
                with gzip.open(pathlib.Path(d) / f"store-{day}.jsonl.gz", "wt") as f:
                    f.write(json.dumps(actor("a/x", 30)) + "\n")
            self.assertEqual(analyze.snapshot_near(d, "2027-01-02").name, "store-2026-12-19.jsonl.gz")
            self.assertEqual(analyze.snapshot_near(d, "2026-12-18").name, "store-2026-12-10.jsonl.gz")
            self.assertIsNone(analyze.snapshot_near(d, "2026-12-10"))

    def test_report_has_section_9(self):
        md = analyze.report([actor("a/grow", 160)], "2027-01-02", [actor("a/grow", 100)], "2026-12-19")
        self.assertIn("## 9. Nichos leves em alta", md)
        self.assertIn("a/grow", md)
        self.assertIn("2026-12-19", md)


if __name__ == "__main__":
    unittest.main()
