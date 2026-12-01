import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from tennis_matchstat_enrich import enrich

class MatchstatEnrichTests(unittest.TestCase):
    @patch.dict("os.environ",{"MATCHSTAT_ENRICH_ENABLED":"1"})
    @patch("tennis_matchstat_enrich.fetch")
    @patch("tennis_matchstat_enrich.summarize")
    def test_enrichment(self, summarize, fetch):
        summarize.side_effect=[dict(player_id=1,wins10=3,wins5=1,loss_streak=3),dict(player_id=2,wins10=8,wins5=4,loss_streak=0)]
        msg,snapshot=enrich({},{"tour":"challenger"},["A","B"],datetime.now(timezone.utc),lambda s:None)
        self.assertIn("50 punti percentuali",msg)
        self.assertFalse(snapshot["coverage_verified"])
        self.assertEqual(fetch.call_count,2)
    @patch.dict("os.environ",{"MATCHSTAT_ENRICH_ENABLED":"1"})
    @patch("tennis_matchstat_enrich.fetch",side_effect=RuntimeError)
    def test_fail_open(self,fetch):
        self.assertEqual(enrich({},{"tour":"atp"},["A","B"],datetime.now(timezone.utc),lambda s:None),("",None))
