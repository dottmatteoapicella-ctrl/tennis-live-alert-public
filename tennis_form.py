"""Local observed singles results, not a complete tour history."""
from datetime import datetime, timezone
import unicodedata

def name_key(name):
    return " ".join(unicodedata.normalize("NFC", name).casefold().split()) if isinstance(name,str) else ""

def stamp(value):
    try:
        d = datetime.fromisoformat(value.replace("Z","+00:00"))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (ValueError,TypeError,AttributeError):
        return None

def observe(state, matches, now):
    from tennis_telegram_outcomes import result_of
    archive = state.setdefault("observed_form", {})
    for m in matches:
        if not isinstance(m,dict) or not m.get("id"):
            continue
        tour = str(m.get("tour") or "").lower()
        if tour not in ("atp","wta","challenger") or m.get("is_doubles") is True or str(m.get("draw","")).lower()=="doubles":
            continue
        players = m.get("players") or {}
        if not isinstance(players,dict):
            continue
        p = [players.get(k) for k in ("p1","p2")]
        if not all(isinstance(x,dict) for x in p):
            continue
        names = [name_key(x.get("name")) for x in p]
        if not all(names) or names[0]==names[1] or any("/" in n for n in names):
            continue
        result = result_of(m)
        if result is None:
            continue
        mid = str(m["id"])
        archive.setdefault(mid, dict(players=names, tour="atp" if tour=="challenger" else tour,
            winner=result[0], observed_at=now.isoformat(), surface=str(m.get("surface") or "").strip().lower()))
    # Bound state size; retain most recently observed results.
    if len(archive)>10000:
        for mid in sorted(archive,key=lambda k:archive[k]["observed_at"])[:-10000]:
            del archive[mid]

def enrich(state, match, names, now):
    tour = str(match.get("tour") or "").lower()
    if tour=="challenger":
        tour="atp"
    keys = [name_key(n) for n in names]
    if not all(keys) or keys[0]==keys[1]:
        return "",None
    rows = [r for mid,r in state.get("observed_form",{}).items() if mid!=str(match.get("id")) and r.get("tour")==tour
            and stamp(r.get("observed_at")) is not None and stamp(r["observed_at"])<now]
    rows.sort(key=lambda r:r["observed_at"],reverse=True)
    stats=[]
    lines=[]
    surface=str(match.get("surface") or "").strip().lower()
    for n,k in zip(names,keys):
        own=[r for r in rows if k in r["players"]]
        recent=own[:10]
        seq=[r["players"][r["winner"]]==k for r in recent]
        wins=sum(seq)
        same=[r for r in own if surface and r.get("surface")==surface][:5]
        streak=0
        for v in seq:
            if v!=seq[0]: break
            streak+=1
        item=dict(sample=len(seq),wins=wins,losses=len(seq)-wins,pct=round(100*wins/len(seq),2) if seq else None,
                  streak=streak,streak_type=("V" if seq[0] else "S") if seq else None,
                  surface_sample=len(same),surface_wins=sum(r["players"][r["winner"]]==k for r in same))
        stats.append(item)
        if seq:
            line=f"{n}: {wins}V-{len(seq)-wins}S ({item['pct']:.1f}%), {len(seq)}/10 osservate"
            line+=f" | Serie {streak}{item['streak_type']}"
            if same: line+=f" | Superficie {item['surface_wins']}V-{len(same)-item['surface_wins']}S ({len(same)}/5)"
            lines.append(line)
        else:
            lines.append(f"{n}: storico non disponibile")
    if not any(x["sample"] for x in stats):
        return "",None
    h2h=[r for r in rows if set(r["players"])==set(keys)]
    h2h_wins=sum(r["players"][r["winner"]]==keys[0] for r in h2h)
    gap=abs(stats[0]["pct"]-stats[1]["pct"]) if all(x["sample"] for x in stats) else None
    if gap is not None: lines.append(f"Differenza forma: {gap:.1f} punti percentuali")
    if h2h: lines.append(f"H2H osservati: {h2h_wins}-{len(h2h)-h2h_wins}")
    return "\n\n📈 Forma recente (partite osservate, ordine di recupero)\n"+"\n".join(lines),dict(players=stats,gap=gap,h2h=[h2h_wins,len(h2h)-h2h_wins])
