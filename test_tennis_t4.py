import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import tennis_t4 as t4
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
