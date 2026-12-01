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
        self.assertEqual([x.kwargs["params"]["offset"] for x in get.call_args_list],[0,500,1000,1500]*2)
        self.assertEqual(len(state["ranking_cache_v3"]["atp"]["rows"]),2000)
        self.assertEqual(len(state["ranking_cache_v3"]["wta"]["rows"]),2000)
        self.assertEqual(enrich(state,{"tour":"challenger"},["Player 0","Player 1999"],0,now+timedelta(hours=2),Mock())[1]["gap"],1999)
        refresh(state,now+timedelta(hours=3),Mock())
        self.assertEqual(get.call_count,8)
