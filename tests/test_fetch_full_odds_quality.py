import unittest

from fetch_full_odds import assess_odds_quality, odds_summary


def platform_with_odds(*, error="", odd="1.90", markets=True):
    match = {
        "match": {"league": "LPL"},
        "markets": {
            "m1": {"odds": {"over": {"odd": odd}, "under": {"odd": "1.90"}}}
        }
        if markets
        else {},
    }
    payload = {"matches": {"1": match}, "league_counts": {"LPL": 1, "LCK": 0}}
    if error:
        payload["error"] = error
    return payload


class OddsQualityTests(unittest.TestCase):
    def test_platform_failure_makes_valid_single_platform_snapshot_partial(self):
        platforms = {
            "PANDA": platform_with_odds(),
            "IMDJ": {"matches": {}, "error": "HTTP 403"},
        }
        status, reasons = assess_odds_quality(platforms)
        self.assertEqual("partial", status)
        self.assertTrue(any("IMDJ failed" in reason for reason in reasons))
        self.assertEqual(2, odds_summary(platforms)["totals"]["valid_odds_count"])

    def test_no_valid_odds_is_failed_even_when_match_objects_exist(self):
        platforms = {
            "PANDA": platform_with_odds(markets=False),
            "IMDJ": {"matches": {}},
        }
        self.assertEqual("failed", assess_odds_quality(platforms)[0])

    def test_invalid_odd_is_reported_as_partial(self):
        platforms = {
            "PANDA": platform_with_odds(odd="not-a-number"),
            "IMDJ": {"matches": {}},
        }
        status, reasons = assess_odds_quality(platforms)
        self.assertEqual("partial", status)
        self.assertTrue(any("invalid odds" in reason for reason in reasons))

    def test_clean_snapshot_is_complete(self):
        platforms = {
            "PANDA": platform_with_odds(),
            "IMDJ": platform_with_odds(),
        }
        self.assertEqual(("complete", []), assess_odds_quality(platforms))


if __name__ == "__main__":
    unittest.main()
