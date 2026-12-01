"""Shared descriptive statistics; never used as a live strategy filter."""
from tennis_rankings import key
from tennis_t4 import timestamp

def summarize(rows,name,now):
    if not isinstance(rows,list) or not key(name):
        return None
    ids=set()
    matches=[]
    seen=set()
    for r in rows:
        if not isinstance(r,dict):
            return None
        a,b=r.get("player1"),r.get("player2")
        if not isinstance(a,dict) or not isinstance(b,dict):
            return None
        if not all(type(p.get("id")) is int and p["id"]>0 and key(p.get("name")) for p in (a,b)):
            return None
        if a["id"]==b["id"] or a["id"]!=r.get("player1Id") or b["id"]!=r.get("player2Id"):
            return None
        candidates=[p["id"] for p in (a,b) if key(p["name"])==key(name)]
        if len(candidates)!=1:
            return None
        pid=candidates[0]
        ids.add(pid)
        mid=r.get("matchId")
        dt=timestamp(r.get("date"))
        if not mid or str(mid) in seen or not dt:
            return None
        seen.add(str(mid))
        if dt.date()>=now.date():
            continue
        if r.get("result_type")!="completed":
            continue
        winner=r.get("match_winner")
        if type(winner) is not int or winner not in (a["id"],b["id"]):
            return None
        tournament=r.get("tournament")
        if not isinstance(tournament,dict):
            return None
        matches.append((dt,winner==pid,tournament.get("courtId"),b["id"] if a["id"]==pid else a["id"]))
    if len(ids)!=1 or len(matches)<10:
        return None
    matches.sort(reverse=True,key=lambda x:x[0])
    if len({x[0] for x in matches})!=len(matches):
        return None
    recent=[x[1] for x in matches[:10]]
    streak=0
    for won in recent:
        if won:
            break
        streak+=1
    return {"player_id":next(iter(ids)),"wins10":sum(recent),"wins5":sum(recent[:5]),"loss_streak":streak,"sequence":recent,"latest_date":matches[0][0].isoformat(),"sample":len(matches),"coverage_verified":False}

def compare(favorite,other):
    if not favorite or not other or favorite["player_id"]==other["player_id"]:
        return None
    return {"favorite":favorite,"other":other,"gap_pp":10*(other["wins10"]-favorite["wins10"]),"coverage_verified":False}
