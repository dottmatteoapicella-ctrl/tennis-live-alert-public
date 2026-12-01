"""Offline T4 shadow ledger. No API or Telegram calls."""
from math import isfinite
from datetime import timedelta
from tennis_t4 import signal, timestamp

def allowance(remaining, reserved_other, verified=False):
    if not verified or type(remaining) is not int or type(reserved_other) is not int:
        return 0
    if not 0<=remaining<=100 or reserved_other<0:
        return 0
    return max(0,remaining-reserved_other-10)

def recent(state, player, now):
    h=state.get("t4_history",{})
    days=h.get("days",{})
    # Require contiguous completed days, including today; never infer missing coverage.
    rows=[]
    for i in range(61):
        day=(now.date()-timedelta(days=i)).isoformat()
        if day not in days:
            return None
        for row in days[day]:
            dt=timestamp(row.get("start"))
            if dt is None or dt>=now:
                continue
            if player in row["players"]:
                rows.append(row)
        rows.sort(key=lambda r:r["start"],reverse=True)
        if len(rows)>=10:
            if len({r["id"] for r in rows})!=len(rows):
                return None
            if len({r["start"] for r in rows[:10]})!=10:
                return None
            return [r["winner"]==player for r in rows[:10]]
    return None

def observe(state, match_id, favorite, other, odds, other_odds, start, now, coverage_verified=False):
    if not match_id or favorite==other or not coverage_verified:
        return False
    if not isinstance(other_odds,(int,float)) or not isfinite(other_odds) or other_odds<=odds:
        return False
    f,o=recent(state,favorite,now),recent(state,other,now)
    if f is None or o is None or not signal(odds,f,o,start,now,True):
        return False
    ledger=state.setdefault("t4_shadow",{})
    mid=str(match_id)
    if mid in ledger:
        return False
    ledger[mid]={"favorite":favorite,"other":other,"odds":odds,"other_odds":other_odds,
                 "favorite_results":f,"other_results":o,"start":start.isoformat(),
                 "observed_at":now.isoformat(),"result":"pending"}
    return True

def settle(state, match_id, players, winner, verified=False):
    row=state.get("t4_shadow",{}).get(str(match_id))
    if not verified or not row or row["result"]!="pending" or set(players)!={row["favorite"],row["other"]} or winner not in players:
        return False
    row["result"]="win" if winner==row["other"] else "loss"
    return True

def report(state):
    rows=list(state.get("t4_shadow",{}).values())
    wins=[r for r in rows if r["result"]=="win"]
    losses=[r for r in rows if r["result"]=="loss"]
    n=len(wins)+len(losses)
    return {"alerts":len(rows),"wins":len(wins),"losses":len(losses),"pending":len(rows)-n,
            "success_pct":100*len(wins)/n if n else None,
            "break_even":n/len(wins) if wins else None,
            "roi_pct":100*(sum(r["other_odds"]-1 for r in wins)-len(losses))/n if n else None}
