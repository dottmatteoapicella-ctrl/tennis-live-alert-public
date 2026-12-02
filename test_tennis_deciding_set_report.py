import io
import json
import unittest
from contextlib import redirect_stdout

from tennis_history_report import deciding_set_report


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
            "included": 2, "excluded": {
                "missing_final_sets": 1, "not_decided_in_third": 1,
                "unsettled_or_neutral": 1, "missing_favorite": 1,
            },
        })
