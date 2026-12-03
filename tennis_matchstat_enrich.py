import os
from tennis_t4_matchstat import fetch
from tennis_matchstat_stats import summarize

def enrich(state,match,names,now,save):
    if os.environ.get("MATCHSTAT_ENRICH_ENABLED")!="1":
        return "",None
    tour=str(match.get("tour") or "").lower()
    tour={"challenger":"atp","challenger men":"atp","challenger women":"wta"}.get(tour,tour)
    if tour not in ("atp","wta") or len(names)!=2 or any(not isinstance(n,str) or "/" in n for n in names):
        return "",None
    if match.get("is_doubles") is True or str(match.get("draw","")).lower()=="doubles":
        return "",None
    try:
        stats=[summarize(fetch(state,tour,n,now,save),n,now) for n in names]
        if not all(stats) or stats[0]["player_id"]==stats[1]["player_id"]:
            return "",None
        lines=["\n\nMatchstat: ultimi incontri restituiti, completezza non verificata"]
        for n,s in zip(names,stats):
            lines.append(f"{n}: {s['wins10']}/10 V, {s['wins5']}/5 V, serie S {s['loss_streak']}")
        lines.append(f"Differenza forma: {abs(stats[0]['wins10']-stats[1]['wins10'])*10} punti percentuali")
        return "\n".join(lines),{"players":stats,"coverage_verified":False,"observed_at":now.isoformat()}
    except Exception:
        print("MATCHSTAT enrichment unavailable")
        return "",None
