"""Shared descriptive statistics; never used as a live strategy filter."""
import re
from tennis_rankings import key
from tennis_form import stamp as timestamp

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
        matches.append((dt,winner==pid,tournament.get("courtId"),b["id"] if a["id"]==pid else a["id"], first_set_lost(r.get("result"),pid==a["id"],winner==pid)))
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
    return {"player_id":next(iter(ids)),"wins10":sum(recent),"wins5":sum(recent[:5]),"loss_streak":streak,"sequence":recent,"latest_date":matches[0][0].isoformat(),"sample":len(matches),"coverage_verified":False,
            "by_court":{str(c):record([x[1] for x in matches if x[2]==c]) for c in sorted({x[2] for x in matches if type(x[2]) is int})},
            "opponents":{str(o):record([x[1] for x in matches if x[3]==o]) for o in {x[3] for x in matches}},
            "comebacks":record([x[1] for x in matches if x[4] is True])}

def compare(favorite,other):
    if not favorite or not other or favorite["player_id"]==other["player_id"]:
        return None
    return {"favorite":favorite,"other":other,"gap_pp":10*(other["wins10"]-favorite["wins10"]),"coverage_verified":False,
            "h2h_favorite_sample":favorite.get("opponents",{}).get(str(other["player_id"])),
            "h2h_other_sample":other.get("opponents",{}).get(str(favorite["player_id"]))}

def record(values):
    n=len(values)
    return {"matches":n,"wins":sum(values),"losses":n-sum(values),"win_pct":100*sum(values)/n if n else None}

def first_set_lost(score,is_player1,won):
    # Score orientation is provisional; reject incomplete or inconsistent scores.
    if not isinstance(score,str):
        return None
    sets=[]
    for token in score.split():
        m=re.fullmatch(r"(\d+)-(\d+)(?:\(\d+\))?",token)
        if not m:
            return None
        a,b=map(int,m.groups())
        hi,lo=max(a,b),min(a,b)
        if not ((hi==6 and lo<=4) or (hi==7 and lo in (5,6))):
            return None
        sets.append((a>b)==is_player1)
    if len(sets) not in (2,3,4,5):
        return None
    target=2 if len(sets)<=3 else 3
    if len(sets)==3 and (sum(sets)==3 or sum(sets)==0):
        target=3
    if max(sum(sets),len(sets)-sum(sets))!=target or (sum(sets)>len(sets)/2)!=won:
        return None
    if sets[-1]!=won:
        return None
    return not sets[0]
