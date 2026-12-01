import unittest
from tennis_t4_shadow import allowance,settle,report,recent
from datetime import datetime,timezone

class ShadowTests(unittest.TestCase):
    def test_quota(self):
        self.assertEqual(allowance(30,10,True),10)
        self.assertEqual(allowance(30,10),0)
        self.assertEqual(allowance(12,5,True),0)
    def test_missing_coverage(self):
        self.assertIsNone(recent({},1,datetime.now(timezone.utc)))
    def test_report(self):
        state={"t4_shadow":{"a":{"favorite":1,"other":2,"other_odds":2.5,"result":"pending"}}}
        self.assertFalse(settle(state,"a",[1,2],2))
        self.assertTrue(settle(state,"a",[1,2],2,True))
        self.assertFalse(settle(state,"a",[1,2],1,True))
        self.assertEqual(report(state)["roi_pct"],150)
