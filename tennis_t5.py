"""T5 is a subset of T1, not an additional notification."""
from math import isfinite

def eligible(odd,favorite,first):
    return type(odd) in (int,float) and isfinite(odd) and 1.61<=odd<=1.80 and favorite in (0,1) and first==1-favorite

def report(state):
    from tennis_history_report import outcome
    rows=[r for r in state.get("telegram_alerts",{}).values() if r.get("message_id") and r.get("alert_type")=="favorito_primo_set" and r.get("t5_shadow") is True]
    counts={k:sum(outcome(r)==k for r in rows) for k in ("success","failure","pending","neutral","unknown")}
    n=counts["success"]+counts["failure"]
    return dict(alerts=len(rows),verified=n,**counts,success_pct=100*counts["success"]/n if n else None,break_even=n/counts["success"] if counts["success"] else None,roi_pct=None)
