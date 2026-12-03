import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import tennis_t2_lay as shadow


class TennisT2LayTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
        self.live = {
            "id": 42, "tour": "challenger", "format": "BO3", "status": "live",
            "players": {"p1": {"name": "Jane Example", "tour": "atp"},
                        "p2": {"name": "Alex Other", "tour": "atp"}},
            "scheduled_time": (self.now - timedelta(hours=2)).isoformat(),
            "score": {"games": [[4, 6, 0], [6, 4, 0]], "sets": [1, 1], "points": ["0", "0"],
                      "accepted_at": (self.now - timedelta(seconds=20)).isoformat(),
                      "timestamp": (self.now - timedelta(seconds=4)).isoformat()},
        }
        self.pair = "alex other|jane example"
        self.state = {"favorites": {self.pair: {
            "favorite": "jane example", "odds": {"jane example": 1.7, "alex other": 2.3},
        }}}

    def event(self, *, update=None, price=1.6, market=shadow.MARKET):
        return {
            "sport_key": "tennis_atp_challenger", "commence_time": self.live["scheduled_time"],
            "home_team": "Other Alex", "away_team": "Example Jane",
            "bookmakers": [{"key": shadow.EXCHANGE, "markets": [
                {"key": market, "last_update": (update or self.now - timedelta(seconds=10)).isoformat(),
                 "outcomes": [{"name": "Other Alex", "price": 2.7},
                              {"name": "Example Jane", "price": price}]}
            ]}],
        }

    @patch.dict("os.environ", {"T2_LAY_ODDS_API_KEY": "mock-key"})
    @patch("tennis_t2_lay.requests.get")
    def test_opening_is_observed_before_t2_and_uses_only_exchange_market(self, get):
        def reserve_first(state):
            self.assertEqual(state["t2_lay_budget"]["calls"], 1)

        get.return_value = Mock(status_code=200)
        get.return_value.json.return_value = [self.event(price=1.40)]
        shadow.observe(self.state, [self.live], {self.pair: 1}, self.now, self.now, reserve_first)
        row = self.state["t2_lay_shadow"]["42"]
        self.assertEqual((row["tour"], row["path"], row["opening"]), ("challenger", "lost_first", "opening"))
        self.assertEqual(row["quote_status"], "in_range")
        self.assertEqual(row["lay"]["exchange"], "betfair_ex_uk")
        self.assertEqual(row["lay"]["price"], "1.4")
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        self.assertEqual(get.call_args.kwargs["params"]["markets"], "h2h")
        shadow.observe(self.state, [self.live], {self.pair: 1}, self.now, self.now, reserve_first)
        get.assert_called_once()

        for events, expected in (
            ([self.event(market="h2h")], "lay_missing"),
            ([self.event(update=self.now + timedelta(seconds=1))], "quote_time_unverified"),
            ([self.event(update=self.now - timedelta(seconds=21))], "quote_time_unverified"),
            ([self.event(), self.event()], "event_ambiguous"),
            ([self.event(price=1.61)], "out_of_range"),
            ([self.event(price=1.60)], "in_range"),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(shadow.lay_quote(events, row, self.now)[1], expected)

    @patch.dict("os.environ", {"T2_LAY_ODDS_API_KEY": ""})
    @patch("tennis_t2_lay.requests.get")
    def test_coverage_without_key_and_late_points_never_call_provider(self, get):
        late = dict(self.live, id=43, score=dict(self.live["score"], points=["15", "0"]))
        unverifiable = dict(self.live, id=44, score=dict(self.live["score"], accepted_at=None))
        shadow.observe(self.state, [self.live, late, unverifiable], {self.pair: 1}, self.now, self.now, Mock())
        rows = self.state["t2_lay_shadow"]
        self.assertEqual(rows["42"]["quote_status"], "source_unconfigured")
        self.assertEqual(rows["43"]["opening"], "missed_opening")
        self.assertEqual(rows["44"]["opening"], "score_unverified")
        get.assert_not_called()

    @patch.dict("os.environ", {"T2_LAY_ODDS_API_KEY": "mock-key"})
    @patch("tennis_t2_lay.requests.get")
    def test_all_attempts_are_capped_per_utc_day(self, get):
        get.return_value = Mock(status_code=200)
        get.return_value.json.return_value = []
        persist = Mock()
        for _ in range(6):
            shadow.quote_events(self.state, self.now, persist)
        self.assertEqual(get.call_count, 4)
        self.assertEqual(persist.call_count, 4)
        self.assertEqual(shadow.quote_events(self.state, self.now, persist)[1], "request_limit")
        shadow.quote_events(self.state, self.now + timedelta(days=1), persist)
        self.assertEqual(get.call_count, 5)

    def test_settlement_validates_identity_and_roi_excludes_retirements(self):
        first = {"players": ["Jane Example", "Alex Other"], "favorite_idx": 0,
                 "first_set_winner_idx": 1, "tour": "challenger",
                 "path": "lost_first", "opening": "opening", "quote_status": "in_range",
                 "lay": {"price": "1.40"}, "result": "pending"}
        self.state["t2_lay_shadow"] = {
            "42": first, "43": dict(first, lay={"price": "1.60"}), "44": dict(first), "45": dict(first),
        }
        final = dict(self.live, status="completed", outcome="completed",
                     score={"games": [[4, 6, 3], [6, 4, 6]]})
        swapped = dict(final, players={"p1": self.live["players"]["p2"], "p2": self.live["players"]["p1"]})
        shadow.settle(self.state, [swapped])
        self.assertEqual(first["result"], "pending")
        favorite_won = dict(final, id=43, score={"games": [[4, 6, 6], [6, 4, 3]]})
        retired = dict(final, id=44, outcome="retired")
        corrected = dict(final, id=45, score={"games": [[6, 4, 3], [4, 6, 6]]})
        shadow.settle(self.state, [final, favorite_won, retired, corrected])

        result = shadow.report(self.state)["by_tour_and_path"]["challenger"]["lost_first"]
        self.assertEqual(result["observed_outcomes"], {"win": 1, "loss": 1, "neutral": 1, "unknown": 1})
        self.assertEqual(result["priced_settled"], 2)
        self.assertEqual(result["profit_units"], 0.35)
        self.assertEqual(result["roi_on_liability_pct"], 35.0)
