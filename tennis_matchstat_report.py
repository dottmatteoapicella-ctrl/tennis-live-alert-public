from collections import defaultdict
from tennis_history_report import outcome
from tennis_t4_shadow import report as shadow_report

def report(state):
    groups=defaultdict(list)
    for r in state.get("telegram_alerts",{}).values():
        kind=r.get("alert_type")
        if not r.get("message_id") or kind not in ("favorito_primo_set","rimonta_terzo_set","break_recovery"):
            continue
        ms=r.get("matchstat") or {}
        p=ms.get("players",[])
        side=r.get("favorite_idx")
        coverage="verified" if ms.get("coverage_verified") is True else "unverified" if p else "missing"
        band="unknown"
        if side in (0,1) and len(p)==2:
            w=p[side].get("wins10")
            if type(w) is int and 0<=w<=10:
                band=next(label for upper,label in [(2,"0-20"),(4,"30-40"),(6,"50-60"),(8,"70-80"),(10,"90-100")] if w<=upper)
        groups[kind,coverage,"form",band].append(outcome(r))
        surface=str(r.get("surface") or "unknown").lower()
        groups[kind,coverage,"surface",surface].append(outcome(r))
        if len(p)==2:
            for i,player in enumerate(p):
                role="favorite" if side==i else "underdog" if side in (0,1) else "player"+str(i+1)
                cb=player.get("comebacks") or {}
                pct=cb.get("win_pct")
                label="unknown" if not isinstance(pct,(int,float)) else str(min(4,int(pct//20))*20)+"-"+str(min(5,int(pct//20)+1)*20)
                groups[kind,coverage,"comeback_"+role,label].append(outcome(r))
                h=player.get("opponents",{}).get(str(p[1-i].get("player_id"))) or {}
                label="unknown" if not h.get("matches") else "positive" if h["wins"]>h["losses"] else "negative" if h["wins"]<h["losses"] else "equal"
                groups[kind,coverage,"h2h_"+role,label].append(outcome(r))
    result=[]
    for (kind,coverage,dimension,band),rows in sorted(groups.items()):
        counts={k:rows.count(k) for k in ("success","failure","pending","neutral","unknown")}
        n=counts["success"]+counts["failure"]
        result.append(dict(strategy=kind,coverage=coverage,dimension=dimension,band=band,alerts=len(rows),**counts,
                           success_pct=100*counts["success"]/n if n else None,
                           break_even=n/counts["success"] if counts["success"] else None))
    return {"strategies":result,"t4_shadow":shadow_report(state)}
