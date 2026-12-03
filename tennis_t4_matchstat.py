"""Opt-in Matchstat adapter. Coverage must be verified separately."""
import os
from datetime import timedelta
from urllib.parse import quote
import requests
from tennis_form import stamp as timestamp

HOST="tennis-api-atp-wta-itf.p.rapidapi.com"

def fetch(state,tour,name,now,save):
    if tour not in ("atp","wta") or not isinstance(name,str) or not name.strip():
        return None
    secret=os.environ.get("MATCHSTAT_API_KEY","").strip()
    if not secret:
        return None
    budget=state.setdefault("t4_matchstat_budget",{})
    day=now.date().isoformat()
    if budget.get("day")!=day:
        budget.update(day=day,count=0)
    cache=state.setdefault("t4_matchstat_cache",{})
    k=tour+":"+name.strip().casefold()
    item=cache.get(k,{})
    fetched=timestamp(item.get("fetched_at"))
    if fetched and timedelta(0)<=now-fetched<timedelta(hours=24):
        return item["rows"]
    if budget.get("count",0)>=45 or now.timestamp()<budget.get("blocked_until",0):
        return None
    budget["count"]+=1
    save(state)
    try:
        r=requests.get("https://"+HOST+"/tennis/v2/"+tour+"/results/player/"+quote(name,safe=""),
                       params={"pageSize":20,"pageNo":1},
                       headers={"X-RapidAPI-Key":secret,"X-RapidAPI-Host":HOST,"Accept":"application/json"},
                       timeout=25,allow_redirects=False)
        remaining=r.headers.get("x-ratelimit-requests-remaining","")
        reset=r.headers.get("x-ratelimit-requests-reset","")
        if not remaining.isdigit() or int(remaining)<=5 or r.status_code==429:
            budget["blocked_until"]=now.timestamp()+(max(1,int(reset)) if reset.isdigit() else 86400)
        if r.status_code!=200:
            print("T4_MATCHSTAT HTTP",r.status_code)
            return None
        p=r.json()
        rows=p.get("data")
        if not isinstance(rows,list) or not 10<=len(rows)<=20:
            return None
        ids=set()
        for row in rows:
            if not isinstance(row,dict) or not all(row.get(f) is not None for f in ("matchId","player1Id","player2Id","match_winner","result_type","tournament")):
                return None
            dt=timestamp(row.get("date"))
            mid=str(row["matchId"])
            if not dt or dt>=now or mid in ids:
                return None
            ids.add(mid)
        rows.sort(key=lambda r:timestamp(r["date"]),reverse=True)
        cache[k]={"fetched_at":now.isoformat(),"rows":rows}
        print("T4_MATCHSTAT rows",len(rows),"coverage unverified")
        return rows
    except (requests.RequestException,ValueError,TypeError,AttributeError,KeyError):
        print("T4_MATCHSTAT unavailable")
        return None
    finally:
        save(state)
