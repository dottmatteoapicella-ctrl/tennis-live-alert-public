import unittest
from tennis_t5 import eligible,report

class T5Tests(unittest.TestCase):
    def test_bounds(self):
        for q in (1.61,1.8):
            self.assertTrue(eligible(q,0,1))
        for q in (1.60,1.81,None,float("nan")):
            self.assertFalse(eligible(q,0,1))
        self.assertFalse(eligible(1.7,0,0))
    def test_report(self):
        r=dict(message_id=1,alert_type="favorito_primo_set",t5_shadow=True,finalized=True,result_marker="✅ PRONOSTICO CONFERMATO")
        s=report({"telegram_alerts":{"a":r,"b":dict(r,t5_shadow=False)}})
        self.assertEqual(s["verified"],1)
        self.assertEqual(s["success_pct"],100)
        self.assertIsNone(s["roi_pct"])
