import unittest
from datetime import datetime, timedelta, timezone
from tennis_t5 import eligible, live_quote, report, telegram_label
from channel_period_report import summarize, render

class T5Tests(unittest.TestCase):
    def test_bounds(self):
        for q in (1.61,1.8):
            self.assertTrue(eligible(q,0,1))
        for q in (1.60,1.81,None,float("nan")):
            self.assertFalse(eligible(q,0,1))
    def test_live(self):
        now = datetime(2026, 12, 4, 10, tzinfo=timezone.utc)
        kickoff = (now - timedelta(hours=1)).isoformat()
        q = dict(group_id="67", group_name="To Win Match", phase="inplay", label="B", odds_dec=1.5)
        m = dict(id="12", home="B", away="A", in_play=True, kickoff_utc=kickoff, score="6-3,1-1",
                 group_status={"67": {"polled_at": now.isoformat()}},
                 quotes=[q, dict(q, label="A", odds_dec=2.5), dict(q, group_id="83", phase="prematch")])
        def find(rows):
            return live_quote(rows, ("A","B"), 1, ([3,1], [6,1]), kickoff, now, now, lambda a,b: a==b)
        self.assertEqual(find([m])["odds"], 1.5)
        self.assertEqual(find([m])["score"], "3-6,1-1")
        alternate = [dict(quote, group_name="Match Winner") for quote in m["quotes"]]
        self.assertEqual(find([dict(m, quotes=alternate)])["odds"], 1.5)
        for override in (dict(phase="prematch"), dict(phase=None), dict(period="2"),
                         dict(group_id="83"), dict(active=False)):
            self.assertIsNone(find([dict(m, quotes=[dict(quote, **override) for quote in alternate])]))
        self.assertIsNone(find([m,m]))
        self.assertIsNone(find([dict(m, score="6-3,2-1")]))
        self.assertIsNone(find([dict(m, group_status={
            "67": {"polled_at": (now - timedelta(seconds=91)).isoformat()},
        })]))
        q["suspended"]=True
        self.assertIsNone(find([m]))

    def test_roi(self):
        now = datetime(2026, 12, 4, 10, tzinfo=timezone.utc)
        quote = {"odds": 1.5, "provider": "MoviOdds", "polled_at": now.isoformat()}
        r = dict(message_id=1, alert_type="favorito_primo_set", t5_shadow=True, finalized=True,
                 result_marker="✅ PRONOSTICO CONFERMATO", t1_live_quote=quote)
        state = {"telegram_alerts": {"a": r, "b": dict(r, t1_live_quote=None, t5_live_quote=2.0)}}
        s = report(state)
        self.assertEqual(s["verified"],2)
        self.assertEqual(s["quoted"],1)
        self.assertEqual(s["priced_verified"],1)
        self.assertEqual(s["roi_pct"],50)
        r.update(channel_chat_id="channel", channel_message_id=42, channel_sent_at=now.isoformat())
        quote_rows = []
        end = now.date() + timedelta(days=1)
        stats = summarize(state, "channel", now.date(), end, quote_rows)
        self.assertEqual(quote_rows, [r])
        self.assertIn("T5 · quote live 1/2 · ROI simulato +50,0% su 1 esiti",
                      render("daily", now.date(), end, *stats, prices={"T5": s}))

    def test_telegram_label(self):
        self.assertIn("T5",telegram_label({"odds": 1.45}))
        self.assertIn("1.45",telegram_label({"odds": 1.45}))
        self.assertIn("non disponibile",telegram_label(None))
