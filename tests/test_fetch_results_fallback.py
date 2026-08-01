import unittest
import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fetch_results import (
    GolMatch,
    SourceMatch,
    TrackedMatch,
    assess_results_quality,
    bo_from_score,
    canonical_team,
    inferred_gol_tournaments,
    latest_valid_odds_file,
    should_use_gol_result,
    status_from_schedule,
)


class FetchResultsFallbackTests(unittest.TestCase):
    def test_uses_gol_when_leaguepedia_row_is_not_final_but_gol_has_score(self):
        group = TrackedMatch(
            league="LPL",
            teams=("Top Esports", "Team WE"),
            canonical_teams=frozenset({"top esports", "team we"}),
            scheduled_utc=datetime(2026, 6, 7, 9, 0, tzinfo=timezone.utc),
            bo=5,
        )
        row = {
            "Team1": "Top Esports",
            "Team2": "Team WE",
            "Team1Score": "",
            "Team2Score": "",
            "Winner": "",
        }
        gol_match = GolMatch(
            league="LPL",
            tournament="LPL 2026 Split 2 Playoffs",
            teams=("Top Esports", "Team WE"),
            canonical_teams=frozenset({"top esports", "team we"}),
            date_text="2026-06-07",
            score=(3, 0),
            round_name="ROUND4",
            patch="16.10",
            base_game_id="79240",
            url="https://gol.gg/game/stats/79240/page-summary/",
        )

        self.assertTrue(should_use_gol_result(group, row, gol_match))

    def test_prefers_leaguepedia_when_row_is_final(self):
        group = TrackedMatch(
            league="LPL",
            teams=("Top Esports", "Team WE"),
            canonical_teams=frozenset({"top esports", "team we"}),
            scheduled_utc=datetime(2026, 6, 7, 9, 0, tzinfo=timezone.utc),
            bo=5,
        )
        row = {"Team1Score": "3", "Team2Score": "0", "Winner": "1"}
        gol_match = GolMatch(
            league="LPL",
            tournament="LPL 2026 Split 2 Playoffs",
            teams=("Top Esports", "Team WE"),
            canonical_teams=frozenset({"top esports", "team we"}),
            date_text="2026-06-07",
            score=(3, 0),
            round_name="ROUND4",
            patch="16.10",
            base_game_id="79240",
            url="https://gol.gg/game/stats/79240/page-summary/",
        )

        self.assertFalse(should_use_gol_result(group, row, gol_match))

    def test_common_lck_and_lpl_aliases_match_source_names(self):
        self.assertEqual(canonical_team("KT"), canonical_team("KT Rolster"))
        self.assertEqual(canonical_team("Gen.G"), canonical_team("Gen.G Esports"))
        self.assertEqual(canonical_team("北京JDG"), canonical_team("JD Gaming"))
        self.assertEqual(canonical_team("NS"), canonical_team("Nongshim RedForce"))
        self.assertEqual(canonical_team("Kiwoom DRX"), canonical_team("DRX"))
        self.assertEqual(canonical_team("BNK FearX"), canonical_team("BNK FEARX"))
        self.assertEqual(canonical_team("深圳NIP"), canonical_team("Ninjas in Pyjamas"))
        self.assertEqual(canonical_team("苏州LNG九号电动"), canonical_team("LNG Esports"))
        self.assertEqual(canonical_team("WBG TapTap"), canonical_team("Weibo Gaming"))
        self.assertEqual(canonical_team("DN SOOPers"), canonical_team("Kwangdong Freecs"))

    def test_gol_tournament_is_inferred_from_current_source_stage(self):
        source = SourceMatch(
            platform="PANDA",
            match_id="1",
            league="LPL",
            teams=("AL", "EDG"),
            canonical_teams=frozenset({"anyones legend", "edward gaming"}),
            scheduled_utc=datetime(2026, 8, 1, 9, 0, tzinfo=timezone.utc),
            bo=3,
            tournament="LPL 中国职业联赛 - 第三赛段",
        )
        group = TrackedMatch(
            league="LPL",
            teams=source.teams,
            canonical_teams=source.canonical_teams,
            scheduled_utc=source.scheduled_utc,
            bo=3,
            sources=[source],
        )
        candidates = inferred_gol_tournaments(
            "LPL",
            [group],
            "2026-08-01",
            {"LPL": [], "LCK": []},
        )
        self.assertEqual("LPL 2026 Split 3", candidates[0])

    def test_failed_primary_and_empty_fallback_is_failed(self):
        group = TrackedMatch(
            league="LPL",
            teams=("AL", "EDG"),
            canonical_teams=frozenset({"anyones legend", "edward gaming"}),
            scheduled_utc=datetime(2026, 8, 1, 9, 0, tzinfo=timezone.utc),
            bo=3,
        )
        status, reasons = assess_results_quality(
            [group],
            [],
            schedule_query_failed=True,
            gol_matches=[],
            unmatched_count=1,
            errors=["rate limited"],
        )
        self.assertEqual("failed", status)
        self.assertTrue(reasons)

    def test_authoritative_empty_date_is_complete(self):
        self.assertEqual(
            ("complete", []),
            assess_results_quality(
                [],
                [],
                schedule_query_failed=False,
                gol_matches=[],
                unmatched_count=0,
                errors=[],
            ),
        )

    def test_partial_series_score_is_live_until_required_wins(self):
        scheduled = datetime(2026, 8, 1, 9, 0, tzinfo=timezone.utc)
        live = {"Team1Score": "1", "Team2Score": "0", "Winner": "", "BestOf": "3"}
        final = {"Team1Score": "2", "Team2Score": "0", "Winner": "", "BestOf": "3"}
        self.assertEqual("live", status_from_schedule(live, scheduled))
        self.assertEqual("final", status_from_schedule(final, scheduled))

    def test_best_of_is_inferred_from_winner_score_not_games_played(self):
        self.assertEqual(5, bo_from_score((3, 0)))
        self.assertEqual(5, bo_from_score((3, 2)))
        self.assertEqual(3, bo_from_score((2, 0)))

    def test_latest_result_tracking_input_can_use_valid_partial_odds(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            payload = {
                "run_status": "partial",
                "platforms": {
                    "PANDA": {
                        "matches": {
                            "1": {"match": {"league": "LPL"}, "markets": {"m": {"odds": {}}}}
                        }
                    }
                },
            }
            path = root / "lpl_lck_odds_partial_20260801_010101_000001.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            with patch("fetch_results.DATA_DIR", root):
                self.assertEqual(path, latest_valid_odds_file())


if __name__ == "__main__":
    unittest.main()
