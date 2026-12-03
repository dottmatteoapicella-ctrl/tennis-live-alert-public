import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import tennis_t4 as t4
import tennis_t4_live
import tennis_telegram_outcomes
from channel_period_report import summarize
from tennis_history_report import outcome


class T4Test(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
        self.start = self.now + timedelta(hours=12)
        self.rankings = [
            {"player_id": 11, "name": "Mario Rossi", "rank": 51, "points": 1000},
            {"player_id": 22, "name": "Paolo Bianchi", "rank": 50, "points": 1001},
        ]
        self.state = {"telegram_alerts": {}, "ranking_cache_v3": {"atp": {
            "fetched_at": self.now.isoformat(), "completed_ts": self.now.timestamp(), "rows": self.rankings,
        }}}
        self.board = [{
            "id": "odds-42", "home": "Rossi Mario", "away": "Paolo Bianchi", "league": "Challenger Test",
            "in_play": False, "kickoff_utc": self.start.isoformat(),
            "group_status": {"83": {"polled_at": self.now.isoformat()}},
            "quotes": [
                {"group_id": "83", "group_name": "To Win Match", "label": "Mario Rossi", "odds_dec": 1.80},
                {"group_id": "83", "group_name": "To Win Match", "label": "Paolo Bianchi", "odds_dec": 2.10},
            ],
        }]
        self.fixture = {
            "id": 42, "status_code": "scheduled", "start_at": self.start.isoformat(),
            "discipline": "singles", "tour": "challenger men", "surface": "hard",
            "competitor1": {"id": 22}, "competitor2": {"id": 11},
        }
        # Six losses with no losing streak of three, and no data for the outsider's form.
        wins = [False, True, False, False, True, False, True, False, True, False]
        self.history = [{
            "id": 100 + i, "start_at": (self.now - timedelta(days=i+1)).isoformat(),
            "status_code": "finished", "discipline": "singles",
            "competitor1": {"id": 11, "winner": won},
            "competitor2": {"id": 200 + i, "winner": not won},
        } for i, won in enumerate(wins)]

    def payload(self):
        return {"success": True, "data": [*self.history, self.fixture], "meta": {"total": 11, "offset": 0}}

    def candidate(self):
        return t4.market_candidates(self.state, self.board, self.now)[0][0]

    def test_inclusive_price_and_window_and_one_place_gap(self):
        self.assertEqual(self.candidate()["ranks"], [51, 50])
        self.board[0]["quotes"][0]["odds_dec"] = 1.01
        self.assertEqual(self.candidate()["favorite"], 0)
        changes = [
            ("kickoff_utc", (self.start + timedelta(seconds=1)).isoformat()),
            ("kickoff_utc", self.now.isoformat()), ("in_play", True),
            ("group_status", {"83": {"polled_at": (self.now - timedelta(minutes=31)).isoformat()}}),
        ]
        for field, value in changes:
            with self.subTest(field=field), patch.dict(self.board[0], {field: value}):
                self.assertEqual(t4.market_candidates(self.state, self.board, self.now)[0], [])
        self.rankings[0]["rank"] = 50
        self.assertEqual(t4.market_candidates(self.state, self.board, self.now)[0], [])
        self.rankings.pop()
        self.assertEqual(t4.market_candidates(self.state, self.board, self.now)[0], [])

    def test_history_requires_six_losses_in_complete_verified_form(self):
        candidate = self.candidate()
        result, reason = t4.verify_history(self.payload(), candidate, self.now)
        self.assertEqual(reason, "qualified")
        self.assertEqual(result[1].count(False), 6)
        incomplete = self.payload()
        incomplete["meta"]["total"] = 12
        self.assertEqual(t4.verify_history(incomplete, candidate, self.now)[1], "incomplete_history")
        self.history[0]["competitor1"] = {"id": 12, "winner": False}
        self.assertEqual(t4.verify_history(self.payload(), candidate, self.now)[1], "player_filter_unverified")
        self.history[0]["competitor1"] = {"id": 11, "winner": True}
        self.history[0]["competitor2"]["winner"] = False
        self.assertEqual(t4.verify_history(self.payload(), candidate, self.now)[1], "form_rejected")

    @patch.dict("os.environ", {"TELEGRAM_CHANNEL_ID": "channel"})
    @patch("tennis_t4.datetime")
    @patch("tennis_t4.request")
    def test_scan_sends_and_records_once_and_reports_channel(self, request, clock):
        request.return_value = (self.payload(), "ok")
        clock.now.return_value = self.now
        send, save = Mock(side_effect=[101, 202]), Mock()
        t4.scan(self.state, self.board, self.now, True, "primary", send, save)
        send.assert_not_called()
        request.assert_not_called()
        t4.scan(self.state, self.board, self.now, False, "primary", send, save)
        t4.scan(self.state, self.board, self.now, False, "primary", send, save)
        self.assertEqual([call.args[0] for call in send.call_args_list], ["primary", "channel"])
        self.assertIn("ultime 10: 4V–6S", send.call_args.args[1])
        record = self.state["telegram_alerts"]["sportstats:42:T4"]
        record["channel_sent_at"] = self.now.isoformat()
        self.assertEqual(record["t4_prices"], [1.80, 2.10])
        self.assertEqual(outcome(record), "pending")
        counts, _, _ = summarize(self.state, "channel", self.now.date(), self.now.date() + timedelta(days=1))
        self.assertEqual(counts["T4"]["pending"], 1)

    @patch("tennis_t4.requests.post")
    @patch("tennis_t4.request")
    def test_result_uses_player_ids_even_when_order_is_reversed(self, request, post):
        candidate = self.candidate()
        with patch("tennis_t4.datetime") as clock, patch.dict("os.environ", {"TELEGRAM_CHANNEL_ID": "channel"}):
            clock.now.return_value = self.now
            t4.publish(self.state, candidate, self.fixture, [True] * 4 + [False] * 6,
                       "primary", Mock(side_effect=[101, 202]), Mock())
        record = self.state["telegram_alerts"]["sportstats:42:T4"]
        played = deepcopy(self.fixture)
        played.update(status_code="finished")
        played["competitor1"]["winner"] = True
        played["competitor2"]["winner"] = False
        request.return_value = ({"data": played}, "ok")
        post.return_value.json.return_value = {"ok": True}
        t4.follow_up(self.state, self.start + timedelta(hours=2), "token", "primary", Mock(), Mock())
        self.assertEqual(outcome(record), "success")
        self.assertEqual(record["winner_idx"], 1)
        self.assertIn("Paolo Bianchi", record["channel_final_text"])

    def live_fixture(self):
        return {
            "id": 4242, "status": "upcoming", "tour": "challenger", "draw": "singles",
            "scheduled_time": self.start.isoformat(), "surface": "hard",
            "players": {
                "p1": {"id": 222, "name": "Paolo Bianchi", "tour": "atp", "ranking_status": "ranked",
                       "ranking": 50, "ranking_points": 1001, "ranking_checked_at": self.now.isoformat()},
                "p2": {"id": 111, "name": "Mario Rossi", "tour": "atp", "ranking_status": "ranked",
                       "ranking": 51, "ranking_points": 1000, "ranking_checked_at": self.now.isoformat()},
            },
        }

    def live_history(self):
        rows = []
        for old in self.history:
            favorite_won = old["competitor1"]["winner"]
            games = [[6, 6], [3, 3]] if favorite_won else [[3, 3], [6, 6]]
            rows.append({
                "id": old["id"], "status": "completed", "outcome": "completed", "draw": "singles",
                "scheduled_time": old["start_at"], "score": {"games": games},
                "players": {"p1": {"id": 111}, "p2": {"id": old["competitor2"]["id"] + 1000}},
            })
        return {"data": rows, "meta": {"has_more": False}}

    @patch.dict("os.environ", {"TELEGRAM_CHANNEL_ID": "channel"})
    @patch("tennis_t4.datetime")
    @patch("tennis_t4_live.fetch")
    def test_upcoming_ranking_fallback_and_market_order(self, fetch, clock):
        self.state["ranking_cache_v3"].clear()
        fixture = self.live_fixture()
        fetch.side_effect = [
            ({"data": [fixture], "meta": {"has_more": False}}, "ok"),
            (self.live_history(), "ok"),
        ]
        clock.now.return_value = self.now
        send, save = Mock(side_effect=[101, 202]), Mock()
        t4.scan(self.state, self.board, self.now, False, "primary", send, save, "key")
        t4.scan(self.state, self.board, self.now, False, "primary", send, save, "key")
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(fetch.call_args.args[-1]["player"], 111)
        self.assertEqual(send.call_count, 2)
        record = self.state["telegram_alerts"]["4242:T4"]
        self.assertEqual(record["t4_player_ids"], [111, 222])
        self.assertEqual(record["ranking"]["source"], "LiveTennisAPI")
        self.assertEqual(record["ranking"]["gap"], 1)

        played = deepcopy(fixture)
        played.update(status="completed", outcome="completed", score={"games": [[6, 6], [0, 0]]})
        with patch("tennis_telegram_outcomes.requests.post") as edit:
            edit.return_value.json.return_value = {"ok": True}
            tennis_telegram_outcomes.update_from_matches(self.state, [played], "token", "primary")
        self.assertEqual(outcome(record), "success")
        self.assertEqual(record["winner_idx"], 1)

    def test_fallback_rejects_unverified_rank_and_incomplete_history(self):
        self.state["ranking_cache_v3"].clear()
        _, candidates, counts = t4.market_candidates(self.state, self.board, self.now)
        fixture = self.live_fixture()
        fixture["players"]["p2"]["ranking_status"] = "unverified"
        self.assertEqual(tennis_t4_live.recover_rankings(
            candidates, [fixture], self.now, t4.FIXTURE_TIME_TOLERANCE, counts,
        ), [])
        incomplete = self.live_history()
        incomplete["meta"]["has_more"] = True
        self.assertEqual(tennis_t4_live.form(incomplete, 111, self.now), (None, "live_history_incomplete"))
