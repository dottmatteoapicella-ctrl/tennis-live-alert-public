import unittest
from unittest.mock import patch,Mock
from datetime import datetime,timezone
from tennis_t4_matchstat import fetch

class MatchstatTests(unittest.TestCase):
    @patch.dict("os.environ",{"MATCHSTAT_API_KEY":"fake"})
    @patch("tennis_t4_matchstat.requests.get")
    def test_budget(self,get):
        now=datetime(2026,12,1,tzinfo=timezone.utc)
        self.assertIsNone(fetch({"t4_matchstat_budget":{"day":"2026-12-01","count":45}},"atp","Player",now,Mock()))
        get.assert_not_called()
    @patch.dict("os.environ",{"MATCHSTAT_API_KEY":"fake"})
    @patch("tennis_t4_matchstat.requests.get")
    def test_cache(self,get):
        now=datetime(2026,12,1,tzinfo=timezone.utc)
        state={"t4_matchstat_cache":{"atp:player":{"fetched_at":now.isoformat(),"rows":[1]}}}
        self.assertEqual(fetch(state,"atp","Player",now,Mock()),[1])
        get.assert_not_called()
    @patch.dict("os.environ",{"MATCHSTAT_API_KEY":"fake"})
    @patch("tennis_t4_matchstat.requests.get")
    def test_low_quota(self,get):
        now=datetime(2026,12,1,tzinfo=timezone.utc)
        get.return_value.headers={"x-ratelimit-requests-remaining":"5","x-ratelimit-requests-reset":"3600"}
        get.return_value.status_code=429
        state={}
        fetch(state,"atp","Player",now,Mock())
        fetch(state,"atp","Other",now,Mock())
        self.assertEqual(get.call_count,1)
