import unittest
from datetime import datetime,timedelta,timezone
from tennis_t4 import signal,parse_result

class T4Tests(unittest.TestCase):
    def test_filters(self):
        now=datetime.now(timezone.utc)
        f=[False]*6+[True]*4
        o=[True]*6+[False]*4
        self.assertTrue(signal(1.8,f,o,now+timedelta(hours=3),now,True))
        self.assertFalse(signal(1.81,f,o,now+timedelta(hours=3),now,True))
        self.assertFalse(signal(1.8,f,o,now+timedelta(hours=3),now))
        self.assertFalse(signal(1.8,f[:-1],o,now+timedelta(hours=3),now,True))
        self.assertFalse(signal(1.8,f,o,now,now,True))
        self.assertFalse(signal(1.8,f,o,now+timedelta(minutes=181),now,True))
        self.assertFalse(signal(1.8,list(reversed(f)),o,now+timedelta(hours=1),now,True))
        self.assertFalse(signal(1.8,f,[True]*5+[False]*5,now+timedelta(hours=1),now,True))
    def test_parser(self):
        row={"id":1,"status":"Finished","discipline":"singles","tour":"atp","start_at":"2026-11-30T12:00:00Z","competitor1":{"id":1,"name":"A One","winner":True},"competitor2":{"id":2,"name":"B Two","winner":False}}
        self.assertEqual(parse_result(row)["winner"],1)
        self.assertIsNone(parse_result(dict(row,status="Retired")))
        self.assertIsNone(parse_result(dict(row,discipline="doubles")))
