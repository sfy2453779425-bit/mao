import unittest

from fetch_full_odds import (
    collect_imdj_matches,
    collect_panda_matches,
    normalize_imdj_markets,
    normalize_panda_markets,
)


class MarketParserFixtureTests(unittest.TestCase):
    def test_panda_match_and_core_market_fixture(self):
        discovery = {
            "data": [
                {
                    "id": 101,
                    "game_id": 45,
                    "tournament_short_name": "LPL 2026 Split 3",
                    "match_cn_team": "AL,EDG",
                    "match_en_team": "Anyone's Legend,EDward Gaming",
                    "bo": 3,
                    "start_time": 1785567600,
                }
            ]
        }
        matches = collect_panda_matches([discovery])
        self.assertEqual("LPL", matches["101"]["league"])
        self.assertEqual("AL,EDG", matches["101"]["teams"])

        payload = {
            "data": [
                {
                    "id": 9001,
                    "cn_name": "击杀总数大小",
                    "odds": [
                        {"name": "大于>28.5", "odd": "1.91", "visible": 1},
                        {"name": "小于<28.5", "odd": "1.89", "visible": 1},
                    ],
                },
                {"id": 9002, "cn_name": "第一滴血", "odds": []},
            ]
        }
        markets = normalize_panda_markets(payload, stage_id=1)
        self.assertEqual(["9001"], list(markets))
        self.assertEqual("1.91", markets["9001"]["odds"]["大于>28.5"]["odd"])

    def test_imdj_match_and_series_market_fixture(self):
        parent = {
            "PMatchNo": 202,
            "ExtMatchId": "external-202",
            "PHTName": "NS",
            "PATName": "BNK FearX",
            "MatchType": "BO3",
            "PMCDate": "2026-08-01T09:00:00Z",
            "Match": [
                {
                    "MatchNo": 7001,
                    "GTName": "BO3 总比赛胜利",
                    "GTCode": "SeriesWin",
                    "Odds": [
                        {
                            "SEL": [
                                {"SName": "{TeamA}", "Odds": 1.8, "HDP": 0, "IsLock": False},
                                {"SName": "{TeamB}", "Odds": 2.0, "HDP": 0, "IsLock": False},
                            ]
                        }
                    ],
                }
            ],
        }
        payload = {
            "Sport": [
                {
                    "LG": [
                        {
                            "LGName": "LCK 2026 Rounds 3-4",
                            "BaseLGName": "LCK",
                            "ParentMatch": [parent],
                        }
                    ]
                }
            ]
        }
        matches = collect_imdj_matches(payload)
        self.assertEqual("LCK", matches["202"]["league"])
        self.assertEqual("NS,BNK FearX", matches["202"]["teams"])

        markets = normalize_imdj_markets(payload)
        self.assertEqual("SeriesWin", markets["7001"]["code"])
        self.assertEqual(1.8, markets["7001"]["odds"]["NS"]["odd"])


if __name__ == "__main__":
    unittest.main()
