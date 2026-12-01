from math import isfinite

def eligible(odd,favorite,first):
    return type(odd) in (int,float) and isfinite(odd) and 1.61<=odd<=1.80 and favorite in (0,1) and first==1-favorite

def live_quote(matches,names,side,name_matches):
    candidates=[]
    for m in matches:
        if not isinstance(m,dict) or m.get("in_play") is not True:
            continue
        a,b=m.get("home"),m.get("away")
        if not isinstance(a,str) or not isinstance(b,str):
            continue
        if not ((name_matches(a,names[0]) and name_matches(b,names[1])) or (name_matches(b,names[0]) and name_matches(a,names[1]))):
            continue
        candidates.append(m)
    if len(candidates)!=1:
        return None
    prices=[]
    for q in candidates[0].get("quotes") or []:
        if not isinstance(q,dict) or str(q.get("group_name","")).strip().lower()!="to win match" or str(q.get("phase","")).lower()!="inplay":
            continue
        label=q.get("label") or q.get("side")
        if not isinstance(label,str) or not name_matches(label,names[side]) or name_matches(label,names[1-side]):
            continue
        if q.get("suspended") is not False or q.get("active") is not True:
            continue
        try:
            v=float(q.get("odds_dec"))
        except (ValueError,TypeError):
            continue
        if isfinite(v) and v>1:
            prices.append(v)
    return prices[0] if len(prices)==1 else None

def report(state):
    from tennis_history_report import outcome
    rows=[r for r in state.get("telegram_alerts",{}).values() if r.get("message_id") and r.get("alert_type")=="favorito_primo_set" and r.get("t5_shadow") is True]
    counts={k:sum(outcome(r)==k for r in rows) for k in ("success","failure","pending","neutral","unknown")}
    n=counts["success"]+counts["failure"]
    priced=[(outcome(r),r.get("t5_live_quote")) for r in rows if outcome(r) in ("success","failure")]
    priced=[(o,q) for o,q in priced if type(q) in (int,float) and isfinite(q) and q>1]
    return dict(alerts=len(rows),verified=n,**counts,success_pct=100*counts["success"]/n if n else None,break_even=n/counts["success"] if counts["success"] else None,priced_verified=len(priced),roi_pct=100*sum(q-1 if o=="success" else -1 for o,q in priced)/len(priced) if priced else None)


def telegram_label(quote):
    price = f"{quote:.2f}" if type(quote) in (int,float) and isfinite(quote) and quote>1 else "non disponibile"
    return "\n\n🎯 T5 – Conferma dello sfavorito (Shadow)\nQuota live sfavorito: " + price
