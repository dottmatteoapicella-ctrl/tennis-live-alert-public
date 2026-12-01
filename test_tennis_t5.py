import unittest
from tennis_t5 import eligible,live_quote,report

class T5Tests(unittest.TestCase):
    def test_bounds(self):
        for q in (1.61,1.8):
            self.assertTrue(eligible(q,0,1))
        for q in (1.60,1.81,None,float("nan")):
            self.assertFalse(eligible(q,0,1))
    def test_live(self):
        q=dict(group_name="to win match",phase="inplay",label="B",odds_dec="1.5",active=True,suspended=False)
        m=dict(home="A",away="B",in_play=True,quotes=[q])
        match=lambda a,b:a==b
        self.assertEqual(live_quote([m],["A","B"],1,match),1.5)
        self.assertIsNone(live_quote([m,m],["A","B"],1,match))
        q["suspended"]=True
        self.assertIsNone(live_quote([m],["A","B"],1,match))
    def test_roi(self):
        r=dict(message_id=1,alert_type="favorito_primo_set",t5_shadow=True,finalized=True,result_marker="✅ PRONOSTICO CONFERMATO",t5_live_quote=1.5)
        s=report({"telegram_alerts":{"a":r,"b":dict(r,t5_live_quote=None)}})
        self.assertEqual(s["verified"],2)
        self.assertEqual(s["priced_verified"],1)
        self.assertEqual(s["roi_pct"],50)

    def test_telegram_label(self):
        from tennis_t5 import telegram_label
        self.assertIn("T5",telegram_label(1.45))
        self.assertIn("1.45",telegram_label(1.45))
        self.assertIn("non disponibile",telegram_label(None))
