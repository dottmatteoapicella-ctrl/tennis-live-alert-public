"""Read-only aggregate report; no network calls."""
import json
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from tennis_telegram_outcomes import favorite_statistics

def odds(r):
    body = r.get("text", "")
    if r.get("alert_type") == "break_recovery":
        m = re.search(r"Quota pre-match: (\d+\.\d+)\s*$", body, re.M)
        return float(m.group(1)) if m else None
    if "💰 QUOTE PRE-MATCH\n" not in body:
        return None
    lines = body.split("💰 QUOTE PRE-MATCH\n", 1)[1].splitlines()[:2]
    players = r.get("players", [])
    if len(lines) != 2 or len(players) != 2:
        return None
    values = []
    for line, player in zip(lines, players):
        m = re.fullmatch(re.escape(player) + r": (\d+\.\d+)", line)
        if not m:
            return None
        values.append(float(m.group(1)))
    return min(values) if min(values) >= 1 and values[0] != values[1] else None

def outcome(r):
    if not r.get("finalized"):
        return "pending"
    if r.get("neutral_reason") == "retired":
        return "neutral"
    if r.get("alert_type") == "break_recovery":
        v = r.get("break_outcome")
        return v if v in ("success", "failure", "neutral") else "unknown"
    return {"✅ PRONOSTICO CONFERMATO":"success", "❌ PRONOSTICO NON CONFERMATO":"failure"}.get(r.get("result_marker"), "unknown")

def summary(rows):
    counts = {k: sum(outcome(r) == k for r in rows) for k in ("success","failure","pending","neutral","unknown")}
    n = counts["success"] + counts["failure"]
    return dict(alerts=len(rows), **counts, success_pct=round(100*counts["success"]/n,2) if n else None)

def favorite_comeback_report(rows):
    groups = {}
    seen = set()
    for r in rows:
        if r.get("alert_type") != "favorito_primo_set":
            continue
        mid = r.get("match_id")
        fav = r.get("favorite_idx")
        if not mid or mid in seen or fav not in (0,1) or r.get("first_set_winner_idx") != 1-fav:
            continue
        seen.add(mid)
        tour = str(r.get("tour") or "").lower()
        if tour not in ("atp","challenger","wta"):
            tour = "unknown"
        surface = str(r.get("surface") or "unknown").lower()
        q = odds(r)
        band = "unknown" if q is None else str(next((b for b in (1.2,1.4,1.6,1.8,2.0) if q<=b), "2.0+"))
        gap = (r.get("ranking") or {}).get("gap")
        rank = "unknown" if type(gap) is not int or gap<0 else str(next((b for b in (10,25,50,100,200) if gap<=b),"200+"))
        winner = r.get("winner_idx")
        result = ("pending" if not r.get("finalized") else "neutral" if r.get("neutral_reason")=="retired" else "unknown" if winner not in (0,1) else "success" if winner==fav else "failure")
        for dimension, value in (("total","all"),("odds",band),("surface",surface),("ranking",rank)):
            key = (tour,dimension,value)
            counts = groups.setdefault(key,dict(success=0,failure=0,pending=0,neutral=0,unknown=0))
            counts[result] += 1
    for (tour,dimension,value), counts in sorted(groups.items()):
        n = counts["success"]+counts["failure"]
        print("TENNIS_FAVORITE_COMEBACK:",json.dumps(dict(tour=tour,dimension=dimension,band=value,alerts=sum(counts.values()),**counts,success_pct=round(100*counts["success"]/n,2) if n else None)))

def report(state):
    rows = [r for r in state.get("telegram_alerts", {}).values() if r.get("message_id")]
    favorite_comeback_report(rows)
    from tennis_t5 import report as t5_report
    print('TENNIS_T5_SHADOW:', json.dumps(t5_report(state)))
    from tennis_matchstat_report import report as matchstat_report
    print("TENNIS_MATCHSTAT_REPORT:", json.dumps(matchstat_report(state)))
    dates = []
    for r in rows:
        try:
            d = datetime.fromisoformat(r["created_at"])
            if d.tzinfo is not None:
                dates.append(d.astimezone(ZoneInfo("Europe/Rome")).date().isoformat())
        except (KeyError, ValueError, TypeError):
            pass
    print("TENNIS_HISTORY:", json.dumps(dict(first=min(dates,default=None),last=max(dates,default=None),dated=len(dates),**summary(rows))))
    print("TENNIS_FORM_ARCHIVE:", len(state.get("observed_form", {})))
    print("TENNIS_FAVORITES:", json.dumps(favorite_statistics(state)))
    for kind in ("favorito_primo_set","rimonta_terzo_set","break_recovery"):
        subset = [r for r in rows if r.get("alert_type") == kind]
        print("TENNIS_STRATEGY:", json.dumps(dict(strategy=kind,**summary(subset))))
        buckets = [[] for _ in range(7)]
        for r in subset:
            q = odds(r)
            i = 6 if q is None or q < 1 else next((i for i,b in enumerate((1.2,1.4,1.6,1.8,2.0)) if q <= b),5)
            buckets[i].append(r)
        for i,b in enumerate(buckets):
            print("TENNIS_ODDS:", json.dumps(dict(strategy=kind,band=i,**summary(b))))
        form_bands = [[] for _ in range(6)]
        for r in subset:
            form = r.get("form") or {}
            gap = form.get("gap")
            complete = len(form.get("players", [])) == 2 and all(p.get("sample")==10 for p in form["players"])
            i = 5 if not complete or gap is None else next((i for i,b in enumerate((10,20,40,60)) if gap<=b),4)
            form_bands[i].append(r)
        for i,b in enumerate(form_bands):
            print("TENNIS_FORM_REPORT:", json.dumps(dict(strategy=kind,band=i,**summary(b))))
        bands = [[] for _ in range(7)]
        for r in subset:
            gap = (r.get("ranking") or {}).get("gap")
            i = 6 if type(gap) is not int or gap < 0 else next((i for i,b in enumerate((10,25,50,100,200)) if gap <= b),5)
            bands[i].append(r)
        for i,b in enumerate(bands):
            print("TENNIS_RANKING_REPORT:", json.dumps(dict(strategy=kind,band=i,**summary(b))))

if __name__ == "__main__":
    path = Path("tennis_stato_nuovo.json")
    if path.exists():
        report(json.loads(path.read_text()))
    else:
        print("TENNIS_HISTORY: state unavailable")
