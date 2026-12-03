import unittest
from unittest.mock import Mock, patch
import tennis_telegram_outcomes as outcomes
import telegram_channel

def match(games, status="finished"):
    return {"id":"42","event_status":status,"players":{"p1":{"name":"A"},"p2":{"name":"B"}},"score":{"games":games}}

def record(kind, favorite=None, first=0):
    return {"match_id":"42","alert_type":kind,"message_id":123,"text":"Alert",
            "players":["A","B"],"favorite_idx":favorite,"first_set_winner_idx":first,"finalized":False}

class OutcomeTests(unittest.TestCase):
    @patch.dict("os.environ", {"TELEGRAM_CHANNEL_ID": "channel"})
    @patch("tennis_telegram_outcomes.requests.post")
    def test_channel_copy_keeps_its_own_message_id_and_receives_same_final(self, post):
        post.return_value.json.return_value = {"ok": True}
        alert = record("favorito_primo_set", favorite=1)
        send = Mock(return_value=456)
        self.assertTrue(telegram_channel.publish(alert, "chat", send))
        self.assertFalse(telegram_channel.publish(alert, "chat", send))
        send.assert_called_once_with("channel", "Alert")
        state = {"telegram_alerts": {"x": alert}}
        self.assertEqual(outcomes.update_from_matches(state, [match([[6, 6], [4, 3]])], "token", "chat"), 1)
        edits = [call.kwargs["data"] for call in post.call_args_list]
        self.assertEqual([(edit["chat_id"], edit["message_id"]) for edit in edits], [("chat", 123), ("channel", 456)])
        self.assertEqual(edits[0]["text"], edits[1]["text"])
        self.assertNotIn("channel_final_text", alert)

    def test_documented_completed_status(self):
        m = match([[6,6],[4,3]], "")
        m.update(status="completed", outcome="completed")
        self.assertEqual(outcomes.result_of(m)[0], 0)

    def test_unresolved_not_final(self):
        m = match([[6,6],[4,3]])
        m.update(status="completed", outcome="unresolved")
        self.assertIsNone(outcomes.result_of(m))

    def test_legacy_final_with_auxiliary_status(self):
        m = match([[6,6],[4,3]])
        m.update(status="archived")
        self.assertEqual(outcomes.result_of(m)[0], 0)

    def test_legacy_final_with_conflicting_live_status(self):
        m = match([[6,6],[4,3]])
        m.update(status="live")
        self.assertIsNone(outcomes.result_of(m))

    def test_no_result_when_live(self):
        self.assertIsNone(outcomes.result_of(match([[6,6],[4,4]],"live")))

    def test_no_result_when_incomplete(self):
        self.assertIsNone(outcomes.result_of(match([[6,2,1],[4,6,2]])))

    @patch("tennis_telegram_outcomes.requests.post")
    def test_favorite_loses_green(self, post):
        post.return_value=Mock()
        post.return_value.json.return_value={"ok":True}
        state={"telegram_alerts":{"x":record("favorito_primo_set",favorite=1)}}
        self.assertEqual(outcomes.update_from_matches(state,[match([[6,6],[4,3]])],"t","c"),1)
        self.assertIn("✅",post.call_args.kwargs["data"]["text"])
        self.assertIn("RISULTATO FINALE: 2-0",post.call_args.kwargs["data"]["text"])
        self.assertEqual(outcomes.update_from_matches(state,[match([[6,6],[4,3]])],"t","c"),0)

    @patch("tennis_telegram_outcomes.requests.post")
    def test_first_set_winner_loses_red(self, post):
        post.return_value=Mock()
        post.return_value.json.return_value={"ok":True}
        state={"telegram_alerts":{"x":record("rimonta_terzo_set",first=0)}}
        self.assertEqual(outcomes.update_from_matches(state,[match([[6,3,3],[4,6,6]])],"t","c"),1)
        self.assertIn("❌",post.call_args.kwargs["data"]["text"])
        self.assertEqual(state["telegram_alerts"]["x"]["final_sets"], [1, 2])

if __name__ == "__main__":
    unittest.main()
