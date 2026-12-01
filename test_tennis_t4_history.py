import unittest
from unittest.mock import patch,Mock
from datetime import datetime,timezone
from tennis_t4_history import refresh

class HistoryTests(unittest.TestCase):
    @patch.dict("os.environ",{"SPORTSTATS_API_KEY":"fake"})
    @patch("tennis_t4_history.requests.get")
    def test_daily(self,get):
        now=datetime(2026,12,1,tzinfo=timezone.utc)
        get.return_value.status_code=200
        get.return_value.json.return_value={"success":True,"data":[],"meta":{"total":0,"offset":0}}
        state={}
        refresh(state,now,Mock())
        refresh(state,now,Mock())
        self.assertEqual(get.call_count,1)
        self.assertEqual(state["t4_history"]["days"],{"2026-11-30":[]})
        self.assertEqual(state["t4_history"]["date"],"2026-11-29")
    @patch.dict("os.environ",{"SPORTSTATS_API_KEY":"fake"})
    @patch("tennis_t4_history.requests.get")
    def test_ranking_day(self,get):
        refresh({"ranking_budget":{"day":"2026-12-01"}},datetime(2026,12,1,tzinfo=timezone.utc),Mock())
        get.assert_not_called()
    @patch.dict("os.environ",{"SPORTSTATS_API_KEY":"fake"})
    @patch("tennis_t4_history.requests.get")
    def test_bad_page(self,get):
        get.return_value.status_code=200
        get.return_value.json.return_value={"success":True,"data":[],"meta":{"total":100,"offset":0}}
        state={}
        refresh(state,datetime(2026,12,1,tzinfo=timezone.utc),Mock())
        self.assertNotIn("days",state["t4_history"])
        self.assertEqual(state["t4_history"]["offset"],0)
