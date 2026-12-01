import unittest
from unittest.mock import patch,Mock
from datetime import datetime,timezone
from tennis_matchstat_enrich import enrich
from tennis_matchstat_report import report

class IntegrationTests(unittest.TestCase):
    @patch.dict("os.environ",{"MATCHSTAT_ENRICH_ENABLED":"0"})
    @patch("tennis_matchstat_enrich.fetch")
    def test_disabled(self,fetch):
        self.assertEqual(enrich({},{"tour":"atp"},["A","B"],datetime.now(timezone.utc),Mock()),("",None))
        fetch.assert_not_called()
    @patch.dict("os.environ",{"MATCHSTAT_ENRICH_ENABLED":"1"})
    @patch("tennis_matchstat_enrich.fetch",side_effect=RuntimeError)
    def test_failure(self,fetch):
        self.assertEqual(enrich({},{"tour":"atp"},["A","B"],datetime.now(timezone.utc),Mock()),("",None))
    def test_report(self):
        state={"telegram_alerts":{str(i):{"message_id":i+1,"alert_type":k,"favorite_idx":0,"matchstat":{"players":[{"wins10":4},{"wins10":7}],"coverage_verified":False}} for i,k in enumerate(("favorito_primo_set","rimonta_terzo_set","break_recovery"))}}
        rows=[r for r in report(state)["strategies"] if r["dimension"]=="form"]
        self.assertEqual(len(rows),3)
        self.assertTrue(all(r["coverage"]=="unverified" and r["pending"]==1 for r in rows))

    def test_advanced_dimensions(self):
        state={"telegram_alerts":{"a":{"message_id":1,"alert_type":"favorito_primo_set","favorite_idx":0,"surface":"hard","matchstat":{"players":[{"wins10":4},{"wins10":7}]}}}}
        rows=report(state)["strategies"]
        self.assertEqual({r["dimension"] for r in rows},{"form","surface","comeback_favorite","comeback_underdog","h2h_favorite","h2h_underdog"})
