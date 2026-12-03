"""Verify T4 pre-match players through the bot's existing LiveTennisAPI account."""

from datetime import timedelta

import requests

import tennis_rankings
from tennis_form import stamp
from tennis_telegram_outcomes import result_of


BASE = "https://api.livetennisapi.com/api/public/v1"
MAX_FIXTURE_AGE = timedelta(hours=2)
MAX_HISTORY_CALLS_PER_MONTH = 12


def fetch(state, key, now, save, kind, path, params):
    from tennis_bot_nuovo import block_tennis_budget, reserve_tennis_request

    month = now.strftime("%Y-%m")
    history = state.setdefault("t4_live_history_budget", {})
    if history.get("month") != month:
        history.clear()
        history.update(month=month, used=0)
    if (not key or (kind == "t4_history" and
                    (history.get("blocked") or history["used"] >= MAX_HISTORY_CALLS_PER_MONTH))
            or not reserve_tennis_request(state, kind, now)):
        return None, "live_budget_or_key"
    if kind == "t4_history":
        history["used"] += 1
        save(state)
    try:
        response = requests.get(f"{BASE}/{path}", params=params, headers={"X-API-Key": key},
                                timeout=8, allow_redirects=False)
        if response.status_code == 429:
            block_tennis_budget(state)
            save(state)
        if response.status_code == 403 and kind == "t4_history":
            history["blocked"] = True
            save(state)
        if response.status_code != 200:
            return None, f"live_http_{response.status_code}"
        payload = response.json()
    except (requests.RequestException, ValueError):
        return None, "live_request_failed"
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return None, "live_payload_invalid"
    return payload, "ok"


def upcoming(state, key, now, save):
    cache = state.get("t4_live_fixtures", {})
    seen = stamp(cache.get("at"))
    if seen and timedelta(0) <= now - seen < MAX_FIXTURE_AGE:
        return cache.get("data", []), "live_fixture_cache"
    attempt = stamp(state.get("t4_live_fixtures_attempt_at"))
    if attempt and timedelta(0) <= now - attempt < MAX_FIXTURE_AGE:
        return [], "live_fixture_retry_later"
    payload, reason = fetch(state, key, now, save, "t4_fixtures", "matches", {
        "status": "upcoming", "draw": "singles", "from": now.isoformat(),
        "to": (now + timedelta(hours=13)).isoformat(), "limit": 200,
    })
    if reason != "live_budget_or_key":
        state["t4_live_fixtures_attempt_at"] = now.isoformat()
    if payload is None:
        return [], reason
    meta = payload.get("meta")
    if not isinstance(meta, dict) or meta.get("has_more") is not False:
        return [], "live_fixtures_incomplete"
    rows = payload["data"]
    state["t4_live_fixtures"] = {"at": now.isoformat(), "data": rows}
    save(state)
    return rows, "live_fixtures_ok"


def fixture_players(row):
    if not isinstance(row, dict) or row.get("draw") != "singles" or row.get("is_doubles") is True:
        return None
    pair = row.get("players")
    if not isinstance(pair, dict):
        return None
    sides = [pair.get("p1"), pair.get("p2")]
    if not all(isinstance(p, dict) and type(p.get("id")) is int and p["id"] > 0
               and p.get("is_doubles_team") is not True for p in sides):
        return None
    return sides if sides[0]["id"] != sides[1]["id"] else None


def recover_rankings(candidates, fixtures, now, time_tolerance, counts):
    recovered = []
    for candidate in candidates:
        keys = [tennis_rankings.key(n) for n in candidate["names"]]
        fixtures_for_pair = []
        for row in fixtures:
            pair = fixture_players(row)
            if not pair or tennis_rankings.ranking_tour(row) != candidate["tour"]:
                continue
            start = stamp(row.get("scheduled_time"))
            if not start or not now < start or abs(start - candidate["start"]) > time_tolerance:
                continue
            player_keys = [tennis_rankings.key(p.get("name")) for p in pair]
            if (player_keys not in (keys, keys[::-1])
                    or str(row.get("status") or "").lower() not in ("upcoming", "scheduled", "notstarted", "not_started")
                    or type(row.get("id")) is not int or row["id"] <= 0):
                continue
            fixtures_for_pair.append((row, pair, player_keys))
        if len(fixtures_for_pair) != 1:
            counts["live_fixture_unverified"] += 1
            continue
        row, pair, player_keys = fixtures_for_pair[0]
        verified = tennis_rankings.live_ranking_pair(row, candidate["tour"], player_keys, now)
        if verified is None:
            counts["live_ranking_unverified"] += 1
            continue
        rankings, ranked_at = verified
        ranks, ids = [r["rank"] for r in rankings], [p["id"] for p in pair]
        if player_keys != keys:
            ranks.reverse()
            ids.reverse()
        counts["live_ranking_verified"] += 1
        side = candidate["favorite"]
        if ranks[side] > ranks[1 - side]:
            recovered.append({
                **candidate, "ranks": ranks, "ids": ids, "ranked_at": ranked_at,
                "provider": "LiveTennisAPI", "fixture": {
                    "id": row["id"], "start_at": row["scheduled_time"], "surface": row.get("surface"),
                },
            })
    return recovered


def form(payload, favorite_id, now):
    meta, rows = payload.get("meta"), payload.get("data")
    if not isinstance(meta, dict) or meta.get("has_more") is not False or not isinstance(rows, list):
        return None, "live_history_incomplete"
    recent, unresolved, seen = [], [], set()
    for row in rows:
        pair = fixture_players(row)
        stamp_at = stamp(row.get("scheduled_time")) if pair else None
        mid = row.get("id") if pair else None
        if (not stamp_at or stamp_at >= now or not pair or favorite_id not in [p["id"] for p in pair]
                or type(mid) is not int or mid <= 0 or mid in seen):
            return None, "live_history_unverified"
        seen.add(mid)
        result = str(row.get("outcome") or "").lower()
        if result in ("retired", "walkover", "default"):
            continue
        verified = result_of(row)
        if verified is None:
            unresolved.append(stamp_at)
            continue
        recent.append((stamp_at, pair[verified[0]]["id"] == favorite_id))
    recent = sorted(recent, reverse=True)[:10]
    if (len(recent) < 10 or len({t for t, _ in recent}) != 10
            or any(t >= recent[-1][0] for t in unresolved)):
        return None, "live_history_incomplete"
    wins = [won for _, won in recent]
    if wins.count(False) < 6:
        return None, "form_rejected"
    return wins, "qualified"
