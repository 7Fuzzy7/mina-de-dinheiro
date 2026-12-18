import gzip
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / "intel"))

import analyze  # noqa: E402
import collect  # noqa: E402
import economics  # noqa: E402
import new_actor  # noqa: E402
import quality_gate  # noqa: E402


def raw_item(user, name, u30, u90, rating=None, price=0.002, cats=("SOCIAL_MEDIA",)):
    return {
        "id": name, "username": user, "name": name, "title": name, "categories": list(cats),
        "currentPricingInfo": {"pricingModel": "PAY_PER_EVENT", "pricingPerEvent": {"actorChargeEvents": {
            "result": {"isPrimaryEvent": True, "eventTieredPricingUsd": {"FREE": {"tieredEventPriceUsd": price}}}}}},
        "stats": {"totalUsers": u90 * 2, "totalUsers7Days": u30 // 4, "totalUsers30Days": u30,
                  "totalUsers90Days": u90, "actorReviewRating": rating, "actorReviewCount": 3},
    }


class CollectTest(unittest.TestCase):
    def test_compact_and_tiered_price(self):
        c = collect.compact(raw_item("dev", "a", 100, 240))
        self.assertEqual(c["slug"], "dev/a")
        self.assertEqual(c["primary_price_usd"], 0.002)
        self.assertNotIn("readmeSummary", c)

    def test_pagination_stops(self):
        pages = {0: [raw_item("d", f"a{i}", 1, 3) for i in range(100)], 100: [raw_item("d", "z", 1, 3)]}
        out = collect.collect(1000, fetcher=lambda off: {"items": pages.get(off, [])}, pause=0)
        self.assertEqual(len(out), 101)


class AnalyzeTest(unittest.TestCase):
    def setUp(self):
        raw = [raw_item("big", "leader", 5000, 9000, 4.8), raw_item("big", "second", 800, 2400, 3.2),
               raw_item("small", "niche", 400, 600, 4.9, cats=("AI_AND_ML", "MCP"))]
        self.actors = [collect.compact(r) for r in raw]

    def test_growth(self):
        self.assertEqual(analyze.growth(self.actors[0]), round(5000 / 3000, 2))

    def test_developers_aggregate(self):
        devs = analyze.developers(self.actors)
        self.assertEqual(devs[0]["username"], "big")
        self.assertEqual(devs[0]["actors"], 2)

    def test_weak_leaders(self):
        self.assertEqual([a["slug"] for a in analyze.weak_leaders(self.actors)], ["big/second"])

    def test_report_marks_estimates(self):
        text = analyze.report(self.actors, "2026-12-10")
        self.assertIn("ESTIMADA", text)
        self.assertIn("small/niche", text)

    def test_main_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            raw = pathlib.Path(d) / "raw"
            raw.mkdir()
            with gzip.open(raw / "store-2026-12-10.jsonl.gz", "wt") as f:
                for a in self.actors:
                    f.write(json.dumps(a) + "\n")
            path = analyze.main(raw, pathlib.Path(d) / "reports")
            self.assertTrue(path.exists())


class EconomicsTest(unittest.TestCase):
    def test_api_actor_is_profitable(self):
        u = economics.unit_economics(economics.RunProfile(results=100, price_per_result=0.002))
        self.assertGreater(u["margem"], 0.75)

    def test_proxy_heavy_actor_loses_money(self):
        u = economics.unit_economics(economics.RunProfile(results=100, price_per_result=0.001, proxy_gb=0.1))
        self.assertLess(u["lucro_por_execucao"], 0)


class FactoryTest(unittest.TestCase):
    def test_new_actor_fails_gate_until_spec_complete(self):
        with tempfile.TemporaryDirectory() as d:
            dest = new_actor.create("demo-actor", "Demo", "Demo actor", d)
            self.assertIn("demo-actor", (dest / ".actor" / "actor.json").read_text())
            results = quality_gate.check(dest, run_tests=False)
            failed = {r["check"] for r in results if not r["ok"]}
            self.assertIn("fonte oficial ou aberta", failed)
            self.assertIn("evidência de demanda registrada", failed)
            self.assertTrue(any(c.startswith("README com") and "palavras" in c for c in failed))

    def test_bad_name_rejected(self):
        with self.assertRaises(ValueError):
            new_actor.create("Bad Name", "x", "y", tempfile.mkdtemp())


if __name__ == "__main__":
    unittest.main()


class OpsTest(unittest.TestCase):
    def test_guard_thresholds(self):
        sys.path.insert(0, str(ROOT / "ops"))
        import usage_guard
        self.assertEqual(usage_guard.decide(3.9), "ok")
        self.assertEqual(usage_guard.decide(4.0), "abort")

    def test_metrics_summary_has_no_revenue_guess(self):
        sys.path.insert(0, str(ROOT / "ops"))
        import metrics
        s = metrics.summarize([{"name": "a", "isPublic": True, "stats": {"totalUsers": 2}}],
                              {"current": {"monthlyUsageUsd": 0.1}, "limits": {"maxMonthlyUsageUsd": 5}})
        self.assertIsNone(s["revenue_usd"])
        self.assertEqual(s["actors"][0]["users_total"], 2)


class ApiClientTest(unittest.TestCase):
    def test_list_and_envelope_responses(self):
        sys.path.insert(0, str(ROOT / "ops"))
        import io
        from unittest import mock
        import apify_api

        def fake(body):
            r = mock.MagicMock()
            r.__enter__.return_value = io.BytesIO(body)
            return r
        with mock.patch("urllib.request.urlopen", return_value=fake(b'[{"a":1}]')):
            self.assertEqual(apify_api.call("GET", "/x", token="t"), [{"a": 1}])
        with mock.patch("urllib.request.urlopen", return_value=fake(b'{"data":{"b":2}}')):
            self.assertEqual(apify_api.call("GET", "/x", token="t"), {"b": 2})


def test_smoke_not_deployed_is_not_a_failure():
    import importlib.util
    spec = importlib.util.spec_from_file_location("smoke_test", ROOT / "ops" / "smoke_test.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.failed([{"status": "SUCCEEDED"}, {"actor": "novo", "status": "NOT_DEPLOYED"}]) == []
    assert len(mod.failed([{"status": "FAILED"}, {"status": "START_FAILED_400"},
                           {"status": "SKIPPED_BUDGET"}])) == 3


def test_charge_limit_check_accepts_bool():
    """No SDK apify 4.x, ChargeResult.event_charge_limit_reached é bool; .get() nele quebraria a execução
    justamente quando o usuário atinge o teto de gasto."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parent.parent
    files = list(root.glob("actors/*/src/main.py")) + [root / "factory/templates/python-actor/src/main.py"]
    bad = [str(f) for f in files
           if re.search(r'event_charge_limit_reached"[^\n]*\)\s*(or \{\})?\s*\.get\(|limit_hit\s*=\s*getattr\([^\n]*or \{\}',
                        f.read_text(encoding="utf-8"))]
    assert not bad, bad
