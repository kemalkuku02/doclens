import unittest

from scripts.load_check import aggregate, verify_result


class MeasurementTests(unittest.TestCase):
    def test_cold_and_warmups_not_pooled_with_results(self):
        observed = aggregate([100, *[50] * 5, *range(1, 31)])
        self.assertEqual(
            observed, {"cold": 100, "count": 30, "p50": 15, "p95": 29, "max": 30}
        )
        for bad in ([1] * 35, [float("nan")] * 36, [-1] * 36):
            with self.assertRaises(ValueError):
                aggregate(bad)

    def test_do_not_silently_drop_missing_jobs_or_slow_commands(self):
        good = {
            "feed_ms": aggregate([80] * 36),
            "recheck_ms": aggregate([250] * 36),
            "correction_ms": aggregate([900] * 36),
            "history": 10000,
            "batch": {"ready": 10, "pages": 10, "peak_rss_mib": 593},
        }
        self.assertEqual(verify_result(good), [])
        for key in ("feed_ms", "recheck_ms", "correction_ms"):
            self.assertEqual(
                verify_result({**good, key: aggregate([1100] * 36)}), [key]
            )
        for batch in (
            {"ready": 9, "pages": 9, "peak_rss_mib": 160},
            {"ready": 10, "pages": 10, "peak_rss_mib": 0},
        ):
            self.assertIn("batch", verify_result({**good, "batch": batch}))
