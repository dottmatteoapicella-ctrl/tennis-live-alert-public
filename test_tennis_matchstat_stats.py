import unittest
from datetime import datetime,timezone,timedelta
from tennis_matchstat_stats import summarize,compare

class SharedStatsTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,1,tzinfo=timezone.utc)
        self.rows=[{"matchId":str(i),"date":(self.now-timedelta(days=i+1)).isoformat(),"player1":{"id":1,"name":"Player A"},"player2":{"id":2,"name":"Player B"},"player1Id":1,"player2Id":2,"match_winner":2 if i<3 else 1,"result_type":"completed","tournament":{"courtId":1}} for i in range(12)]
    def test_form(self):
        a=summarize(self.rows,"Player A",self.now)
        b=summarize(self.rows,"Player B",self.now)
        self.assertEqual((a["wins10"],a["wins5"],a["loss_streak"]),(7,2,3))
        self.assertEqual(compare(a,b)["gap_pp"],-40)
        self.assertFalse(a["coverage_verified"])
    def test_retired(self):
        self.rows[0]["result_type"]="retired"
        self.assertEqual(summarize(self.rows,"Player A",self.now)["loss_streak"],2)
    def test_duplicate(self):
        self.rows.append(self.rows[0])
        self.assertIsNone(summarize(self.rows,"Player A",self.now))
    def test_wrong_winner(self):
        self.rows[0]["match_winner"]=99
        self.assertIsNone(summarize(self.rows,"Player A",self.now))
