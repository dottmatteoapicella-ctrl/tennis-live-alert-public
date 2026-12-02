import os
import re
import unicodedata
import requests

URL = "https://api.sportstatsapi.com/api/v1/tennis/rankings"
TTL = 7 * 86400
PAGE_LIMIT = 500
TARGET = 2000


class InvalidRankingPage(ValueError):
    """A validation failure with a reason safe to include in public logs."""


def valid_player(row):
    return (
        isinstance(row, dict)
        and isinstance(row.get("name"), str)
        and bool(key(row["name"]))
        and type(row.get("rank")) is int
        and row["rank"] > 0
        and type(row.get("points")) is int
        and row["points"] >= 0
    )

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
        budget.update(day=day, count=0)
    ts = now.timestamp()
    if budget.get("count", 0) >= 8 or ts - budget.get("last", 0) < 60 or ts < budget.get("blocked_until", 0):
        return
    first = budget.get("next_tour", "atp")
    tours = ("wta", "atp") if first == "wta" else ("atp", "wta")
    for tour in tours:
        entry = cache.setdefault(tour, {})
        if entry.get("fetched_at") and ts - entry.get("completed_ts", 0) < TTL:
            continue
        if ts < entry.get("retry_at", 0):
            continue
        work = entry.get("work", [])
        if work and ts - entry.get("work_started_ts", 0) >= TTL:
            work = []
            entry.pop("work", None)
            entry.pop("work_started_ts", None)
            entry.pop("work_fetched_at", None)
        offset = len(work)
        budget["count"] += 1
        budget["last"] = ts
        budget["next_tour"] = "wta" if tour == "atp" else "atp"
        save(state)
        try:
            response = requests.get(URL, params={"tour":tour,"limit":PAGE_LIMIT,"offset":offset},
                                    headers={"Authorization":"Bearer "+secret}, timeout=15)
            response.raise_for_status()
            remaining = response.headers.get("X-Quota-Remaining")
            if isinstance(remaining, str) and remaining.isdigit() and int(remaining) <= 10:
                budget["blocked_until"] = ts + 86400
            payload = response.json()
            if not isinstance(payload, dict) or payload.get("success") is not True:
                raise InvalidRankingPage("invalid_response")
            data = payload.get("data")
            if not isinstance(data, list) or len(data) > PAGE_LIMIT:
                raise InvalidRankingPage("invalid_page_size")
            meta = payload.get("meta")
            meta = meta if isinstance(meta, dict) else {}
            total = meta.get("total")
            has_more = meta.get("has_more")
            if not data and (not work or has_more is True or (type(total) is int and offset < total)):
                raise InvalidRankingPage("unexpected_empty_page")
            if not all(map(valid_player, data)):
                raise InvalidRankingPage("invalid_player_row")
            if {r["rank"] for r in work} & {r["rank"] for r in data}:
                raise InvalidRankingPage("overlapping_ranks")
            if not work:
                entry.update(work_started_ts=ts, work_fetched_at=now.isoformat())
            work.extend(data)
            entry["work"] = work
            entry.pop("retry_at", None)
            print("TENNIS_RANKING valid", tour, "offset", offset, "rows", len(data), "total", total)
            if type(total) is int:
                has_more = len(work) < total
            elif type(has_more) is not bool:
                has_more = len(data) == PAGE_LIMIT
            if len(work) >= TARGET or not has_more:
                entry.update(rows=work[:TARGET], fetched_at=now.isoformat(), completed_ts=ts)
                for field in ("work", "work_started_ts", "work_fetched_at"):
                    entry.pop(field, None)
                print("TENNIS_RANKING fetched",tour,len(entry["rows"]))
        except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
            status = getattr(getattr(exc,"response",None),"status_code",None)
            entry["retry_at"]=ts+86400
            if status in (401,403,429):
                budget["blocked_until"]=ts+86400
            reason = str(exc) if isinstance(exc, InvalidRankingPage) else status or type(exc).__name__
            print("TENNIS_RANKING unavailable", tour, "offset", offset, "reason", reason, "retained", len(work))
        save(state)
        return

def enrich(state, match, names, favorite, now, save):
    tour = str(match.get("tour") or "").strip().lower()
    if tour in ("challenger","challenger men","atp challenger"):
        tour = "atp"
    elif tour in ("challenger women","wta challenger"):
        tour = "wta"
    if tour not in ("atp", "wta"):
        print("TENNIS_RANKING name_match unknown unsupported_tour")
        return "", None
    entry = state.get("ranking_cache_v3",{}).get(tour,{})
    ts = now.timestamp()
    partial = not (entry.get("fetched_at") and ts - entry.get("completed_ts", 0) < TTL * 2)
    if partial and not (entry.get("work_fetched_at") and ts - entry.get("work_started_ts", 0) < TTL):
        print("TENNIS_RANKING name_match", tour or "unknown", "cache_unavailable")
        return "", None
    rows = entry["work"] if partial else entry["rows"]
    fetched_at = entry["work_fetched_at"] if partial else entry["fetched_at"]
    found = []
    for name in names:
        candidates = [r for r in rows if isinstance(r, dict) and key(name) and key(r.get("name")) == key(name)]
        if len(candidates) != 1:
            print("TENNIS_RANKING name_match", tour, "ambiguous" if candidates else "missing")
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
    print("TENNIS_RANKING name_match", tour, "matched_partial" if partial else "matched")
    snapshot = dict(tour=tour, players=found, gap=gap, points_gap=points, favorite_better=better, fetched_at=fetched_at, partial=partial)
    label = tour.upper() + (" (parziale)" if partial else "")
    text = "\n\n📊 Ranking " + label + "\n" + "\n".join(f"{n}: n. {r['rank']} ({r['points']} pt)" for n,r in zip(names,found))
    text += f"\nDifferenza: {gap} posizioni, {points} punti"
    if better is not None:
        text += "\nFavorito meglio classificato: " + ("SÌ" if better else "NO")
    return text + "\nFonte: SportStatsAPI (sportstatsapi.com)", snapshot
