from datetime import date
import unittest
from unittest.mock import patch

from channel_period_report import ALERTS_KEY, render, report_period, summarize


class ChannelReportTest(unittest.TestCase):
    def test_calendar_boundaries(self):
        self.assertEqual(report_period("monthly", date(2027, 1, 1)), (date(2026, 12, 1), date(2027, 1, 1)))
        self.assertEqual(report_period("daily", date(2028, 3, 1)), (date(2028, 2, 29), date(2028, 3, 1)))

    def test_counts_only_confirmed_channel_posts_on_local_day(self):
        start, end = report_period("daily", date(2026, 12, 3))
        row = dict({"alert_type":"favorito_primo_set","finalized":True,"result_marker":"✅ PRONOSTICO CONFERMATO","t5_shadow":True}, channel_chat_id="channel", channel_message_id=42,
                   channel_sent_at="2026-12-01T23:00:00Z")
        state = {ALERTS_KEY: {
            "inside": row,
            "end": dict(row, channel_sent_at="2026-12-02T23:00:00Z"),
            "private": dict(row, channel_message_id=None),
            "old_channel": dict(row, channel_chat_id="another-channel"),
            "undated": dict(row, channel_sent_at="2026-12-02T12:00:00"),
        }}
        summary = summarize(state, "channel", start, end)
        counts = summary[0]
        self.assertEqual(counts["T1"], {"success": 1})
        self.assertEqual(sum(sum(row.values()) for row in counts.values()), 1)
        self.assertEqual(summary[-1], 1)
        message = render("daily", start, end, *summary)
        self.assertIn("Alert nel canale: 1", message)
        self.assertIn("T1" + " · 1 alert · ✅ 1 · ❌ 0", message)

    def test_underdog_recovery_is_counted_as_a_confirmed_event(self):
        start, end = report_period("daily", date(2026, 12, 4))
        recovered = dict(
            alert_type="underdog_break_recovery", finalized=True, break_outcome="success",
            channel_chat_id="channel", channel_message_id=42,
            channel_sent_at="2026-12-03T11:00:00Z",
        )
        totals = summarize({ALERTS_KEY: {"one": recovered}}, "channel", start, end)
        self.assertIn("T3 sfavorita · Recuperi verificati: 1", render("daily", start, end, *totals))
        self.assertFalse(totals[0]["T3"])

    @patch.dict("os.environ", {"TELEGRAM_CHANNEL_ID": "channel", "TELEGRAM_CHAT_ID": "private",
                              "TELEGRAM_BOT_TOKEN": "fake"})
    @patch("channel_period_report.send_report")
    @patch("channel_period_report.load_report_state", return_value={})
    def test_preview_reads_state_without_sending(self, load, send):
        from channel_period_report import main
        with patch("sys.argv", ["channel_period_report.py", "preview"]):
            main()
        load.assert_called_once()
        send.assert_not_called()
