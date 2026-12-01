import os
import re
import unicodedata
import requests

URL = "https://api.sportstatsapi.com/api/v1/tennis/rankings"
TTL = 7 * 86400

def key(name):
    s = unicodedata.normalize("NFKD", str(name or ""))
    return tuple(sorted(re.findall(r"[a-z0-9]+", "".join(c for c in s if not unicodedata.combining(c)).casefold())))

def refresh(state, now, save):
    """One ranking request per run, at most eight per day, independently of alerts."""
    secret = os.environ.get("SPORTSTATS_API_KEY", "").strip()
    if not secret:
        return
    cache = state.setdefault("ranking_cache_v3", {})
    budget = state.setdefault("ranking_budget", {})
    day = now.date().isoformat()
    if budget.get("day") != day:
        budget.clear()
        budget.update(day=day, count=0)
    ts = now.timestamp()
    if budget.get("count", 0) >= 8 or ts - budget.get("last", 0) < 60 or ts < budget.get("blocked_until", 0):
        return
    for tour in ("atp", "wta"):
        entry = cache.setdefault(tour, {})
        if entry.get("fetched_at") and ts - entry.get("completed_ts", 0) < TTL:
            continue
        if ts < entry.get("retry_at", 0):
            continue
        work = entry.setdefault("work", [])
        offset = len(work)
        budget["count"] += 1
        budget["last"] = ts
        save(state)
        try:
            response = requests.get(URL, params={"tour":tour,"limit":500,"offset":offset},
                                    headers={"Authorization":"Bearer "+secret}, timeout=15)
            response.raise_for_status()
            payload = response.json()
            data = payload.get("data")
            if payload.get("success") is not True or not isinstance(data,list) or len(data)>500:
                raise ValueError("Invalid ranking response")
            valid = [r for r in data if isinstance(r,dict) and isinstance(r.get("name"),str)
                     and key(r["name"]) and type(r.get("rank")) is int and r["rank"]>0
                     and type(r.get("points")) is int and r["points"]>=0]
            meta = payload.get("meta") or {}
            total = meta.get("total")
            if len(valid)!=len(data) or (offset and not data and type(total) is int and offset<total):
                raise ValueError("Invalid ranking page")
            if set(r["rank"] for r in work) & set(r["rank"] for r in valid):
                raise ValueError("Repeated ranking page")
            work.extend(valid)
            print("TENNIS_RANKING valid",tour,"offset",offset,"rows",len(valid),"total",total)
            if len(work)>=2000 or (type(total) is int and len(work)>=total) or (type(total) is not int and len(data)<500):
                if not work:
                    raise ValueError("Empty ranking")
                entry.update(rows=work[:2000],fetched_at=now.isoformat(),completed_ts=ts)
                entry.pop("work",None)
                print("TENNIS_RANKING fetched",tour,len(entry["rows"]))
            remaining = response.headers.get("X-Quota-Remaining")
            if isinstance(remaining,str) and remaining.isdigit() and int(remaining)<=10:
                budget["blocked_until"] = ts+86400
        except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
            status = getattr(getattr(exc,"response",None),"status_code",None)
            entry.pop("work",None)
            entry["retry_at"]=ts+86400
            if status in (401,403,429):
                budget["blocked_until"]=ts+86400
            print("TENNIS_RANKING unavailable",tour,status or type(exc).__name__)
        save(state)
        return

def enrich(state, match, names, favorite, now, save):
    tour = str(match.get("tour") or "").lower()
    if tour in ("challenger","challenger men","atp challenger"):
        tour = "atp"
    elif tour in ("challenger women","wta challenger"):
        tour = "wta"
    entry = state.get("ranking_cache_v3",{}).get(tour,{})
    if not entry.get("fetched_at") or now.timestamp()-entry.get("completed_ts",0)>=TTL*2:
        return "", None
    found = []
    for name in names:
        candidates = [r for r in entry["rows"] if isinstance(r, dict) and key(name) and key(r.get("name")) == key(name)]
        if len(candidates) != 1:
            print("TENNIS_RANKING name_match", tour, len(candidates))
            return "", None
        r = candidates[0]
        if type(r.get("rank")) is not int or r["rank"] <= 0 or type(r.get("points")) is not int or r["points"] < 0:
            return "", None
        found.append({"rank":r["rank"], "points":r["points"]})
    if len(found) != 2 or key(names[0]) == key(names[1]):
        return "", None
    gap = abs(found[0]["rank"] - found[1]["rank"])
    points = abs(found[0]["points"] - found[1]["points"])
    better = found[favorite]["rank"] < found[1-favorite]["rank"] if favorite in (0,1) else None
    snapshot = dict(tour=tour, players=found, gap=gap, points_gap=points, favorite_better=better, fetched_at=entry["fetched_at"])
    text = "\n\n📊 Ranking " + tour.upper() + "\n" + "\n".join(f"{n}: n. {r['rank']} ({r['points']} pt)" for n,r in zip(names,found))
    text += f"\nDifferenza: {gap} posizioni, {points} punti"
    if better is not None:
        text += "\nFavorito meglio classificato: " + ("SÌ" if better else "NO")
    return text + "\nFonte: SportStatsAPI (sportstatsapi.com)", snapshot
