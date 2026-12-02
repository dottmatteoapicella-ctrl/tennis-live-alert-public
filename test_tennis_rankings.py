import unittest
from unittest.mock import patch, Mock
from datetime import datetime, timezone, timedelta
from tennis_rankings import enrich, refresh

class RankingTests(unittest.TestCase):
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
