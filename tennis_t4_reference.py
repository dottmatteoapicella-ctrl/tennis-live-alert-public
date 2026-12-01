from datetime import timedelta
from tennis_rankings import key
from tennis_t4 import timestamp

def reference(state, player_id, name, now):
    days=state.get("t4_history",{}).get("days",{})
    rows=[]
    seen=set()
    # Today must also be covered, otherwise a recently completed match may be missing.
    for offset in range(61):
        day=(now.date()-timedelta(days=offset)).isoformat()
        if day not in days or not isinstance(days[day],list):
            return None
        for r in days[day]:
            if player_id not in r.get("players",[]):
                continue
            players=r["players"]
            names=r.get("names",[])
            if len(players)!=2 or len(names)!=2 or players[0]==players[1]:
                return None
            i=players.index(player_id)
            dt=timestamp(r.get("start"))
            mid=r.get("id")
            if not dt or dt>=now or dt.date().isoformat()!=day or not mid or mid in seen or key(names[i])!=key(name) or r.get("winner") not in players:
                return None
            if dt.date()==now.date():
                return None
            opponent=key(names[1-i])
            if not opponent:
                return None
            seen.add(mid)
            rows.append({"date":dt.isoformat(),"opponent_key":opponent,"won":r["winner"]==player_id})
        if len(rows)>=10:
            return sorted(rows,key=lambda r:r["date"],reverse=True)
    return None
