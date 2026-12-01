"""T4 experimental rules. No network or Telegram side effects."""
from datetime import datetime, timedelta, timezone
from math import isfinite
from tennis_rankings import key

TOURS = {"atp", "wta", "challenger men", "challenger women", "challenger"}

def timestamp(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (ValueError, TypeError, AttributeError):
        return None

def parse_result(row):
    if row.get("status") != "Finished" or row.get("discipline") != "singles" or row.get("tour") not in TOURS:
        return None
    dt = timestamp(row.get("start_at"))
    a,b = row.get("competitor1"),row.get("competitor2")
    if not dt or not all(isinstance(p,dict) for p in (a,b)):
        return None
    if not all(type(p.get("id")) is int and p["id"]>0 and key(p.get("name")) for p in (a,b)):
        return None
    if a["id"]==b["id"] or type(a.get("winner")) is not bool or type(b.get("winner")) is not bool or a["winner"]==b["winner"]:
        return None
    if not row.get("id"):
        return None
    return {"id":str(row["id"]), "start":dt.isoformat(), "players":[a["id"],b["id"]],
            "names":[a["name"],b["name"]], "winner":a["id"] if a["winner"] else b["id"], "tour":row["tour"]}

def signal(odds, favorite_results, other_results, start, now, coverage_verified=False):
    """Sequences newest first; caller must independently verify completeness."""
    if not coverage_verified or start is None or not now < start <= now+timedelta(minutes=180):
        return False
    if not isinstance(odds,(float,int)) or not isfinite(odds) or not 1.01<=odds<=1.80:
        return False
    if any(len(seq)!=10 or any(type(v) is not bool for v in seq) for seq in (favorite_results,other_results)):
        return False
    f,o = sum(favorite_results),sum(other_results)
    return f<=4 and not any(favorite_results[:3]) and o>=6 and o-f>=2
