import io
import json
import unittest
from contextlib import redirect_stdout

from tennis_history_report import deciding_set_report, historical_deciding_set_ids
from tennis_telegram_outcomes import recover_final_sets


class DecidingSetReportTests(unittest.TestCase):
    def test_counts_only_verified_deciders_with_a_favorite(self):
        base = dict(
            alert_type="rimonta_terzo_set", finalized=True, players=["A", "B"],
            text="💰 QUOTE PRE-MATCH\nA: 1.40\nB: 3.00", first_set_winner_idx=0,
            winner_idx=1, final_sets=[1, 2], tour="atp",
        )
        rows = [
            dict(base, match_id="1"),
            dict(base, match_id="1"),
            dict(base, match_id="2", tour="wta", first_set_winner_idx=1,
                 winner_idx=0, final_sets=[2, 1]),
            dict(base, match_id="3", final_sets=None),
            dict(base, match_id="4", final_sets=[2, 3]),
            dict(base, match_id="5", neutral_reason="retired"),
            dict(base, match_id="6", text="💰 QUOTE PRE-MATCH\nA: 1.90\nB: 1.90"),
        ]
        output = io.StringIO()
        with redirect_stdout(output):
            deciding_set_report(rows)
        reports = [json.loads(line.split(": ", 1)[1]) for line in output.getvalue().splitlines()]
        by_group = {(r["tour"], r["path"], r["odds_band"]): r for r in reports[:-1]}
        atp = by_group["atp", "won_first_set", "1.40"]
        self.assertEqual((atp["matches"], atp["favorite_losses"], atp["underdog_break_even"]), (1, 1, 1.0))
        wta = by_group["wta", "lost_first_set", "1.40"]
        self.assertEqual((wta["matches"], wta["favorite_wins"], wta["underdog_break_even"]), (1, 1, None))
        self.assertEqual(reports[-1], {
            "included": 2, "recorded": 2, "reconstructed": 0, "excluded": {
                "missing_final_sets": 1, "not_decided_in_third": 1,
                "unsettled_or_neutral": 1, "missing_favorite": 1,
            },
        })

    def test_recovers_legacy_decider_only_when_three_set_format_is_known(self):
        record = dict(
            alert_type="rimonta_terzo_set", finalized=True, message_id=1,
            players=["A", "B"], match_id="7", first_set_winner_idx=1, winner_idx=1,
            result_marker="✅ PRONOSTICO CONFERMATO",
            text="🏆 ATP Challenger Maia\n📊 4-6 6-3 1-0\n💰 QUOTE PRE-MATCH\nA: 1.40\nB: 3.00",
        )
        five_set = dict(record, match_id="8", text=record["text"].replace("ATP Challenger Maia", "ATP Roland Garros"))
        conflict = dict(record, match_id="9", text=record["text"].replace("4-6 6-3", "6-4 3-6"))
        started = dict(record, match_id="10", text=record["text"].replace("1-0", "0-0"))
        rows = [record, five_set, conflict, started]
        self.assertEqual(historical_deciding_set_ids(rows), {"8", "9", "10"})
        output = io.StringIO()
        with redirect_stdout(output):
            deciding_set_report(rows)
        reports = [json.loads(line.split(": ", 1)[1]) for line in output.getvalue().splitlines()]
        matching = next(r for r in reports[:-1] if r["path"] == "lost_first_set" and r["odds_band"] == "all")
        self.assertEqual((matching["tour"], matching["matches"], matching["favorite_losses"]), ("challenger", 1, 1))
        self.assertEqual(reports[-1], {
            "included": 1, "recorded": 0, "reconstructed": 1, "excluded": {"missing_final_sets": 3},
        })

    def test_provider_backfill_requires_same_match_players_and_winner(self):
        record = dict(alert_type="rimonta_terzo_set", finalized=True, message_id=1,
                      players=["A", "B"], match_id="7", first_set_winner_idx=1, winner_idx=0)
        state = {"telegram_alerts": {"7:rimonta_terzo_set": record}}
        finished = dict(id=7, status="finished", outcome="completed",
                        score={"games": [[4, 6, 6], [6, 3, 2]]},
                        players={"p1": {"name": "A"}, "p2": {"name": "B"}})
        self.assertEqual(recover_final_sets(state, [dict(finished, id=8)]), 0)
        self.assertEqual(recover_final_sets(state, [dict(finished, players={"p1": {"name": "B"}, "p2": {"name": "A"}})]), 0)
        self.assertEqual(recover_final_sets(state, [dict(finished, score={"games": [[4, 6, 2], [6, 3, 6]]})]), 0)
        self.assertEqual(recover_final_sets(state, [finished]), 1)
        self.assertEqual(record["final_sets"], [2, 1])
        self.assertEqual(recover_final_sets(state, [finished]), 0)
