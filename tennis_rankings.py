import os
import re
import unicodedata
import requests

URL = "https://api.sportstatsapi.com/api/v1/tennis/rankings"
TTL = 7 * 86400

def key(name):
    s = unicodedata.normalize("NFKD", str(name or ""))
    return tuple(sorted(re.findall(r"[a-z0-9]+", "".join(c for c in s if not unicodedata.combining(c)).casefold())))

def enrich(state, match, names, favorite, now, save):
    tour = str(match.get("tour") or "").lower()
    if tour == "challenger":
        tour = "atp"
    secret = os.environ.get("SPORTSTATS_API_KEY", "").strip()
    if tour not in ("atp", "wta") or not secret:
        return "", None
    cache = state.setdefault("ranking_cache", {})
    entry = cache.get(tour, {})
    ts = now.timestamp()
    if not entry or ts - entry.get("attempt", 0) >= TTL:
        entry = {"attempt": ts, "rows": []}
        cache[tour] = entry
        save(state)
        try:
            response = requests.get(URL, params={"tour": tour, "limit": 500}, headers={"Authorization": "Bearer " + secret}, timeout=15)
            response.raise_for_status()
            payload = response.json()
            if payload.get("success") is not True or not isinstance(payload.get("data"), list):
                raise ValueError("Invalid ranking response")
            entry["rows"] = payload["data"]
            entry["fetched_at"] = now.isoformat()
            save(state)
            print("TENNIS_RANKING fetched", tour, len(entry["rows"]))
        except (requests.RequestException, ValueError, TypeError, AttributeError):
            print("TENNIS_RANKING unavailable", tour)
            return "", None
    if not entry.get("fetched_at") or ts - entry.get("attempt", 0) >= TTL:
        return "", None
    found = []
    for name in names:
        candidates = [r for r in entry["rows"] if isinstance(r, dict) and key(name) and key(r.get("name")) == key(name)]
        if len(candidates) != 1:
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
