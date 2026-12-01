"""Opt-in collector; not invoked by production bot yet."""
import os
from datetime import timedelta
import requests
from tennis_t4 import parse_result

URL = "https://api.sportstatsapi.com/api/v1/tennis/matches"

def refresh(state, now, save):
    secret = os.environ.get("SPORTSTATS_API_KEY", "").strip()
    if not secret:
        return
    h = state.setdefault("t4_history", {})
    today = now.date()
    day = today.isoformat()
    first = (today-timedelta(days=60)).isoformat()
    last = (today-timedelta(days=1)).isoformat()
    if h.get("attempt_day")==day or state.get("ranking_budget",{}).get("day")==day:
        return
    if not first <= h.get("date","") <= last:
        h.update(date=last,offset=0,work={},total=None)
    date = h["date"]
    offset = h["offset"]
    h["attempt_day"]=day
    save(state)
    try:
        r=requests.get(URL,params={"date":date,"discipline":"singles","status":"Finished","limit":100,"offset":offset},
                       headers={"Authorization":"Bearer "+secret},timeout=20,allow_redirects=False)
        if r.status_code != 200:
            print("T4_HISTORY HTTP",r.status_code)
            return
        p=r.json()
        rows,meta=p.get("data"),p.get("meta")
        if p.get("success") is not True or not isinstance(rows,list) or not isinstance(meta,dict):
            raise ValueError("envelope")
        total=meta.get("total")
        if type(total) is not int or total<0 or meta.get("offset")!=offset or meta.get("warnings") or len(rows)!=min(100,max(0,total-offset)):
            raise ValueError("pagination")
        if offset and total!=h.get("total"):
            h.update(offset=0,work={},total=None)
            raise ValueError("changed total")
        work=dict(h["work"])
        for row in rows:
            if not isinstance(row,dict) or not row.get("id") or str(row["id"]) in work:
                raise ValueError("duplicate or invalid row")
            parsed=parse_result(row)
            if parsed is None and row.get("tour") in {"atp","wta","challenger","challenger men","challenger women"}:
                raise ValueError("invalid relevant result")
            if parsed and parsed["start"][:10]!=date:
                raise ValueError("wrong date")
            work[str(row["id"])]=parsed
        h.update(work=work,total=total,offset=offset+len(rows))
        if h["offset"]==total:
            h.setdefault("days",{})[date]=[v for v in work.values() if v is not None]
            h.update(date= (now.date().fromisoformat(date)-timedelta(days=1)).isoformat(),offset=0,work={},total=None)
        h["days"]={k:v for k,v in h.get("days",{}).items() if first<=k<=last}
        print("T4_HISTORY coverage",len(h["days"]),"/60")
    except (requests.RequestException,ValueError,TypeError,AttributeError,KeyError) as exc:
        print("T4_HISTORY unavailable",type(exc).__name__)
    finally:
        save(state)
