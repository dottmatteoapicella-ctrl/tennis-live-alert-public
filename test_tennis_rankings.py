import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch, Mock
from datetime import datetime, timezone, timedelta
from tennis_rankings import enrich, refresh, report_live_coverage, restore_atp_checkpoint, stored_alert_coverage
import tennis_bot_nuovo

class RankingTests(unittest.TestCase):
    def test_live_challenger_uses_verified_wta_rankings_already_in_match_payload(self):
        now = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
        checked_at = now - timedelta(days=1)
        common = {"tour": "wta", "ranking_status": "ranked", "ranking_checked_at": now.isoformat()}
        match = {"tour": "challenger", "players": {
            "p1": dict(common, id=1, name="Jane Example", ranking=280, ranking_points=200),
            "p2": dict(common, id=2, name="Alex Other", ranking=320, ranking_points=175,
                       ranking_checked_at=checked_at.isoformat()),
        }}
        names = tennis_bot_nuovo.players_of(match)
        state = {}
        save = Mock()
        output = io.StringIO()
        with patch("tennis_rankings.requests.get") as get, redirect_stdout(output):
            report_live_coverage(state, [(match, names)], now)
            text, snapshot = enrich(state, match, names, 0, now, save)
        get.assert_not_called()
        save.assert_not_called()
        coverage = json.loads(output.getvalue().splitlines()[0].split("live_coverage ", 1)[1])
        self.assertEqual(coverage["wta"]["matched_2"], 1)
        self.assertEqual(snapshot["gap"], 40)
        self.assertEqual(snapshot["points_gap"], 25)
        self.assertEqual(snapshot["fetched_at"], checked_at.isoformat())
        self.assertEqual(snapshot["source"], "LiveTennisAPI")
        self.assertTrue(snapshot["favorite_better"])
        self.assertIn("Ranking WTA", text)
        self.assertIn("Fonte: LiveTennisAPI", text)

    def test_invalid_live_rankings_fall_back_to_the_complete_cached_pair(self):
        now = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
        common = {"tour": "atp", "ranking_status": "ranked", "ranking_checked_at": now.isoformat()}
        first = dict(common, id=1, name="Chris Example", ranking=60, ranking_points=500)
        second = dict(common, id=2, name="Alex Other", ranking=90, ranking_points=300)
        names = (first["name"], second["name"])
        state = {"ranking_cache_v3": {"atp": {
            "rows": [{"name": names[0], "rank": 62, "points": 480},
                     {"name": names[1], "rank": 95, "points": 280}],
            "fetched_at": now.isoformat(), "completed_ts": now.timestamp(),
        }}}
        for invalid in (
            {"ranking_status": "unranked"}, {"ranking_status": "unverified"},
            {"ranking_checked_at": (now - timedelta(days=8)).isoformat()},
            {"ranking_checked_at": (now + timedelta(seconds=1)).isoformat()},
            {"ranking_points": None}, {"ranking": True}, {"name": "Another Player"},
            {"id": 1}, {"tour": "wta"}, {"is_doubles_team": True},
        ):
            with self.subTest(invalid=invalid):
                match = {"tour": "atp", "players": {"p1": first, "p2": dict(second, **invalid)}}
                text, snapshot = enrich(state, match, names, None, now, Mock())
                self.assertEqual(snapshot["source"], "SportStatsAPI")
                self.assertEqual([row["rank"] for row in snapshot["players"]], [62, 95])
                self.assertIn("Fonte: SportStatsAPI", text)
                self.assertEqual(enrich({}, match, names, None, now, Mock()), ("", None))

    @patch.dict("os.environ", {"SPORTSTATS_API_KEY": "fake"})
    @patch("tennis_rankings.requests.get")
    def test_profile_requires_exact_full_name_and_uses_existing_daily_allowance(self, get):
        now = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
        rows = [{"name": "J. Example", "rank": 34, "points": 100, "player_id": 45},
                {"name": "A Other", "rank": 2, "points": 900, "player_id": 46}]
        alert = {"tour": "atp", "message_id": 1, "created_at": now.isoformat(),
                 "players": ["Jane Example", "A Other"]}
        for profile in ({"id": 45, "name": "Jane Example"},
                        {"id": 45, "name": "J. Example"},
                        {"id": 54, "name": "Jane Example"}):
            with self.subTest(profile=profile):
                state = {"telegram_alerts": {"one": alert},
                         "ranking_budget": {"day": now.date().isoformat(), "count": 7},
                         "ranking_cache_v3": {"atp": {"rows": rows, "fetched_at": now.isoformat(),
                                                       "completed_ts": now.timestamp()}}}
                get.reset_mock()
                get.return_value.headers = {}
                get.return_value.json.return_value = {"success": True, "data": profile}
                refresh(state, now, Mock())
                refresh(state, now+timedelta(minutes=15), Mock())
                get.assert_called_once()
                self.assertTrue(get.call_args.args[0].endswith("/tennis/players/45"))
                self.assertEqual(state["ranking_budget"]["count"], 8)
                self.assertEqual(state["ranking_budget"]["profile_count"], 1)
                _, snapshot = enrich(state, alert, alert["players"], 0, now, Mock())
                self.assertEqual(snapshot is not None, profile == {"id": 45, "name": "Jane Example"})

    def test_restores_only_recent_valid_atp_rows_and_keeps_current_state(self):
        now = datetime(2026, 12, 3, 9, tzinfo=timezone.utc)
        rows = [{"name": "A One", "rank": 1, "points": 100},
                {"name": "B Two", "rank": 2, "points": 90},
                {"name": "A One", "rank": 1, "points": 100}]
        checkpoint = {"ranking_cache_v3": {"atp": {"work": rows}}, "telegram_alerts": {"old": {}}}
        state = {"ranking_cache_v3": {"wta": {"work": []}}, "telegram_alerts": {"new": {}},
                 "ranking_budget": {"day": "2026-12-03", "count": 8}}
        self.assertEqual(restore_atp_checkpoint(state, checkpoint, now-timedelta(days=8), now), 0)
        self.assertEqual(restore_atp_checkpoint(state, checkpoint, now-timedelta(days=1), now), 3)
        self.assertEqual(restore_atp_checkpoint(state, checkpoint, now-timedelta(days=1), now), 0)
        self.assertEqual(state["telegram_alerts"], {"new": {}})
        self.assertEqual(state["ranking_cache_v3"]["wta"], {"work": []})
        self.assertEqual(state["ranking_cache_v3"]["atp"]["next_offset"], 3)
        self.assertEqual(state["ranking_budget"]["count"], 8)

    @patch.dict("os.environ", {"SPORTSTATS_API_KEY": "fake"})
    @patch("tennis_rankings.requests.get")
    def test_provider_offset_counts_skipped_rows_and_allows_distinct_players_tied_in_rank(self, get):
        now = datetime(2026, 12, 3, 9, tzinfo=timezone.utc)
        first = {"name": "A One", "rank": 1, "points": 100, "player_id": 1}
        second = {"name": "B Two", "rank": 1, "points": 100, "player_id": 2}
        first_page, second_page = Mock(headers={}), Mock(headers={})
        first_page.json.return_value = {"success": True, "data": [first, {"rank": 1}],
                                        "meta": {"total": 3, "offset": 0}}
        second_page.json.return_value = {"success": True, "data": [second],
                                         "meta": {"total": 3, "offset": 2}}
        get.side_effect = [first_page, second_page]
        state = {"ranking_cache_v3": {"wta": {"fetched_at": now.isoformat(),
                                               "completed_ts": now.timestamp(), "rows": []}}}
        refresh(state, now, Mock())
        refresh(state, now+timedelta(minutes=15), Mock())
        self.assertEqual([call.kwargs["params"]["offset"] for call in get.call_args_list], [0, 2])
        self.assertEqual(state["ranking_cache_v3"]["atp"]["rows"], [first, second])

    def test_audit_deduplicates_and_uses_the_current_cache_without_network(self):
        now = datetime(2026, 12, 3, 9, tzinfo=timezone.utc)
        alert = {"message_id": 1, "match_id": "11", "created_at": now.isoformat(),
                 "tour": "challenger", "players": ["One A", "B Two"]}
        state = {"telegram_alerts": {
            "first": alert, "duplicate": dict(alert, message_id=2),
            "wta": dict(alert, match_id="12", tour="wta"),
            "old": dict(alert, match_id="13", created_at=(now-timedelta(days=8)).isoformat()),
        }, "ranking_cache_v3": {"atp": {
            "work": [{"name": "A One", "rank": 20, "points": 100}],
            "work_fetched_at": now.isoformat(), "work_started_ts": now.timestamp(),
        }}}
        with patch("tennis_rankings.requests.get") as get:
            audit = stored_alert_coverage(state, now)
        get.assert_not_called()
        self.assertEqual(audit["sample_size"], 2)
        self.assertTrue(audit["cache"]["atp"]["partial"])
        self.assertEqual(audit["by_tour"]["atp"]["matched_1"], 1)
        self.assertEqual(audit["by_tour"]["wta"]["reasons"], {"cache_unavailable": 1})
        self.assertNotIn("One A", json.dumps(audit))

    def test_main_refreshes_rankings_when_live_budget_is_exhausted(self):
        state = {}
        env = dict.fromkeys(
            ("TENNIS_API_KEY", "MOVIODDS_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"),
            "fake",
        )
        now = datetime(2026, 12, 2, 20, tzinfo=timezone.utc)
        with (
            patch.dict("os.environ", env),
            patch.object(tennis_bot_nuovo, "load_state", return_value=state),
            patch.object(tennis_bot_nuovo, "save_state") as save,
            patch.object(tennis_bot_nuovo, "datetime", wraps=datetime) as clock,
            patch.object(tennis_bot_nuovo, "reserve_tennis_request", return_value=False) as reserve,
            patch.object(tennis_bot_nuovo, "get_live") as get_live,
            patch.object(tennis_bot_nuovo, "recover_results"),
            patch.object(tennis_bot_nuovo.tennis_rankings, "refresh") as refresh_rankings,
        ):
            clock.now.return_value = now
            tennis_bot_nuovo.main()
            refresh_rankings.assert_called_once_with(state, now, save)
            reserve.assert_called_once()
            get_live.assert_not_called()

    @patch.dict("os.environ", {"SPORTSTATS_API_KEY":"fake"})
    @patch("tennis_rankings.requests.get")
    def test_cache(self, get):
        get.return_value.json.return_value = {"success":True,"data":[{"name":"A One","rank":12,"points":500},{"name":"B Two","rank":85,"points":100}] + [{"name":f"Player {i}","rank":i+100,"points":10} for i in range(98)]}
        state = {}
        now = datetime.now(timezone.utc)
        args = (state, {"tour":"atp"}, ["One A","B Two"], 0, now, Mock())
        refresh(state, now, Mock())
        text, snapshot = enrich(*args)
        self.assertEqual(snapshot["gap"],73)
        self.assertEqual(snapshot["points_gap"],400)
        self.assertTrue(snapshot["favorite_better"])
        self.assertEqual(enrich(*args)[1],snapshot)
        self.assertEqual(get.call_count,1)
        self.assertEqual(enrich(state, {"tour":"atp"}, ["Unknown","B Two"], 0, now, Mock()), ("",None))

    @patch.dict("os.environ", {"SPORTSTATS_API_KEY":""})
    @patch("tennis_rankings.requests.get")
    def test_no_key(self,get):
        self.assertEqual(enrich({}, {"tour":"wta"}, ["A","B"], 0, datetime.now(timezone.utc), Mock()), ("",None))
        get.assert_not_called()

    @patch.dict("os.environ", {"SPORTSTATS_API_KEY":"fake"})
    @patch("tennis_rankings.requests.get")
    def test_pagination(self, get):
        def page(**kwargs):
            offset = kwargs["params"]["offset"]
            response = Mock()
            response.headers = {}
            response.json.return_value = {"success":True,"meta":{"total":2000},"data":[{"name":f"Player {i}","rank":i+1,"points":10} for i in range(offset,offset+500)]}
            return response
        get.side_effect = lambda url, **kwargs: page(**kwargs)
        state = {}
        now = datetime.now(timezone.utc)
        for i in range(8):
            refresh(state,now+timedelta(minutes=15*i),Mock())
        self.assertEqual(get.call_count,8)
        params = [x.kwargs["params"] for x in get.call_args_list]
        self.assertEqual([p["offset"] for p in params], [0, 0, 500, 500, 1000, 1000, 1500, 1500])
        self.assertEqual([p["tour"] for p in params], ["atp", "wta"] * 4)
        self.assertEqual(len(state["ranking_cache_v3"]["atp"]["rows"]),2000)
        self.assertEqual(len(state["ranking_cache_v3"]["wta"]["rows"]),2000)
        self.assertEqual(enrich(state,{"tour":"challenger"},["Player 0","Player 1999"],0,now+timedelta(hours=2),Mock())[1]["gap"],1999)
        refresh(state,now+timedelta(hours=3),Mock())
        self.assertEqual(get.call_count,8)

    @patch.dict("os.environ", {"SPORTSTATS_API_KEY": "fake"})
    @patch("tennis_rankings.requests.get")
    def test_retains_partial_page_and_continues_other_tour_after_invalid_page(self, get):
        state = {}
        save = Mock()
        now = datetime(2026, 12, 2, 8, tzinfo=timezone.utc)
        first_page = [{"name": f"Player {rank}", "rank": rank, "points": 100} for rank in range(1, 101)]
        second_page = [{"name": f"Player {rank}", "rank": rank, "points": 50} for rank in range(101, 201)]

        def response(data):
            page = Mock()
            page.headers = {}
            page.json.return_value = {"success": True, "meta": {"total": 200}, "data": data}
            return page

        get.side_effect = [response(data) for data in (first_page, first_page, first_page, second_page, second_page)]
        for i in range(4):
            refresh(state, now + timedelta(minutes=15 * i), save)

        cache = state["ranking_cache_v3"]
        self.assertEqual(cache["atp"]["work"], first_page)
        self.assertEqual(len(cache["wta"]["rows"]), 200)
        text, ranking = enrich(state, {"tour": "atp"}, ["Player 1", "Player 2"], 0, now, save)
        self.assertTrue(ranking["partial"])
        self.assertIn("ATP (parziale)", text)
        self.assertEqual(enrich(state, {"tour": "atp"}, ["Player 1", "Player 101"], 0, now, save), ("", None))
        refresh(state, now + timedelta(days=1, hours=1), save)
        self.assertEqual(get.call_args.kwargs["params"]["offset"], 100)
        self.assertEqual(len(cache["atp"]["rows"]), 200)
        self.assertNotIn("work", cache["atp"])

    @patch("tennis_rankings.requests.get")
    def test_live_coverage_handles_two_one_and_no_matches(self, get):
        now = datetime(2026, 12, 2, 8, tzinfo=timezone.utc)
        state = {"ranking_cache_v3": {"atp": {
            "fetched_at": now.isoformat(),
            "completed_ts": now.timestamp(),
            "rows": [
                {"name": "Á One", "rank": 10, "points": 100},
                {"name": "B Two", "rank": 20, "points": 50},
                {"name": "C Three", "rank": 30, "points": 40},
                {"name": "Three C", "rank": 40, "points": 30},
            ],
        }}}
        output = io.StringIO()
        with redirect_stdout(output):
            report_live_coverage(state, [
                ({"tour": "ATP"}, ["One A", "B Two"]),
                ({"tour": "Challenger"}, ["B Two", "C Three"]),
                ({"tour": "atp"}, ["Unknown", "Missing"]),
                ({"tour": "atp"}, None),
                ({"tour": "WTA"}, ["A One", "B Two"]),
                ({}, ["A One", "B Two"]),
            ], now)

        prefix = "TENNIS_RANKING metadata live_coverage "
        self.assertTrue(output.getvalue().startswith(prefix))
        report = json.loads(output.getvalue()[len(prefix):])
        self.assertEqual(report["atp"], {
            "matches": 4, "matched_2": 1, "matched_1": 1, "matched_0": 2,
            "reasons": {"ambiguous": 1, "missing": 1, "invalid_pair": 1},
        })
        self.assertEqual(report["wta"]["reasons"], {"cache_unavailable": 1})
        self.assertEqual(report["unknown"]["reasons"], {"unsupported_tour": 1})
        get.assert_not_called()
