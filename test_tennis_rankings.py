import unittest
from unittest.mock import patch, Mock
from datetime import datetime, timezone
from tennis_rankings import enrich

class RankingTests(unittest.TestCase):
    @patch.dict("os.environ", {"SPORTSTATS_API_KEY":"fake"})
    @patch("tennis_rankings.requests.get")
    def test_cache(self, get):
        get.return_value.json.return_value = {"success":True,"data":[{"name":"A One","rank":12,"points":500},{"name":"B Two","rank":85,"points":100}] + [{"name":f"Player {i}","rank":i+100,"points":10} for i in range(98)]}
        state = {}
        now = datetime.now(timezone.utc)
        args = (state, {"tour":"atp"}, ["One A","B Two"], 0, now, Mock())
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
