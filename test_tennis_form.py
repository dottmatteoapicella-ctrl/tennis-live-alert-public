import unittest
from datetime import datetime, timezone, timedelta
from tennis_form import observe, enrich

class FormTests(unittest.TestCase):
    def test_observed_only(self):
        now=datetime.now(timezone.utc)
        match=dict(id="1",tour="atp",event_status="finished",players={"p1":{"name":"A"},"p2":{"name":"B"}},score={"games":[[6,6],[3,4]]},surface="clay")
        state={}
        observe(state,[match,match,dict(match,id="2",event_status="live"),dict(match,id="3",is_doubles=True)],now)
        self.assertEqual(len(state["observed_form"]),1)
        self.assertEqual(enrich(state,dict(match,id="1"),["A","B"],now+timedelta(seconds=1)),("",None))
        text,snap=enrich(state,dict(match,id="4"),["A","B"],now+timedelta(seconds=1))
        self.assertEqual(snap["players"][0]["wins"],1)
        self.assertEqual(snap["players"][1]["losses"],1)
        self.assertEqual(snap["h2h"],[1,0])
        self.assertIn("1/10",text)
        self.assertEqual(snap["players"][0]["surface_sample"],1)
    def test_empty(self):
        self.assertEqual(enrich({},{"tour":"wta"},["A","B"],datetime.now(timezone.utc)),("",None))
