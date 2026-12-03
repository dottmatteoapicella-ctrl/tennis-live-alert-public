import json
import os
import re
import unicodedata
from collections import Counter

import requests

from tennis_form import stamp

URL = "https://api.sportstatsapi.com/api/v1/tennis/rankings"
PLAYER_URL = "https://api.sportstatsapi.com/api/v1/tennis/players"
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
        budget.update(day=day, count=0, profile_count=0)
    ts = now.timestamp()
    if budget.get("count", 0) >= 8 or ts - budget.get("last", 0) < 60 or ts < budget.get("blocked_until", 0):
        return
    if budget.get("count", 0) >= 2 and verify_one_profile(state, now, budget, secret, save):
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
            entry.pop("next_offset", None)
        offset = entry.get("next_offset", len(work))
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
            if type(meta.get("offset")) is int and meta["offset"] != offset:
                raise InvalidRankingPage("unexpected_offset")
            if not data and (not work or has_more is True or (type(total) is int and offset < total)):
                raise InvalidRankingPage("unexpected_empty_page")
            valid = [row for row in data if valid_player(row)]
            if data and not valid:
                raise InvalidRankingPage("no_valid_players")
            if valid and not valid_page_order(work, valid):
                raise InvalidRankingPage("overlapping_or_unordered_players")
            if not work:
                entry.update(work_started_ts=ts, work_fetched_at=now.isoformat())
            work.extend(valid)
            entry["work"] = work
            entry["next_offset"] = offset + len(data)
            entry.pop("retry_at", None)
            print("TENNIS_RANKING valid", tour, "offset", offset, "rows", len(valid),
                  "total", total, "invalid", len(data) - len(valid))
            if type(total) is int:
                has_more = entry["next_offset"] < total
            elif type(has_more) is not bool:
                has_more = len(data) == PAGE_LIMIT
            if len(work) >= TARGET or not has_more:
                entry.update(rows=work[:TARGET], fetched_at=now.isoformat(), completed_ts=ts)
                for field in ("work", "work_started_ts", "work_fetched_at", "next_offset"):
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
    verify_one_profile(state, now, budget, secret, save)


def abbreviated_key(name):
    parts = key(name)
    initials = tuple(part for part in parts if len(part) == 1)
    surname = tuple(part for part in parts if len(part) > 1)
    return (initials[0], surname) if len(initials) == 1 and surname else None


def profile_candidate(state, now):
    full_names = {"atp": {}, "wta": {}}
    for alert in state.get("telegram_alerts", {}).values():
        if not isinstance(alert, dict) or not alert.get("message_id"):
            continue
        when = stamp(alert.get("created_at"))
        tour = ranking_tour(alert)
        names = alert.get("players")
        if tour not in full_names or not when or not 0 <= (now - when).total_seconds() < TTL or not isinstance(names, list):
            continue
        for name in names:
            parts = key(name) if isinstance(name, str) else ()
            if len(parts) < 2 or any(len(part) == 1 for part in parts):
                continue
            for i, part in enumerate(parts):
                signature = part[0], parts[:i] + parts[i + 1:]
                full_names[tour].setdefault(signature, set()).add(parts)

    verified = state.get("ranking_profile_names", {})
    attempts = state.get("ranking_profile_attempts", {})
    for tour, names_by_signature in full_names.items():
        source = ranking_source(state, tour, now)
        if source is None or not names_by_signature:
            continue
        exact = index_players(source[0], verified)
        abbreviated = {}
        for row in source[0]:
            signature = abbreviated_key(row.get("name"))
            if signature in names_by_signature:
                abbreviated.setdefault(signature, []).append(row)
        for signature, rows in abbreviated.items():
            guesses = names_by_signature[signature]
            if len(rows) != 1 or len(guesses) != 1:
                continue
            expected = next(iter(guesses))
            if match_player(exact, expected)[1] != "missing":
                continue
            player_id = rows[0].get("player_id")
            if type(player_id) is not int or player_id <= 0:
                continue
            identity = str(player_id)
            if identity not in verified and now.timestamp() - attempts.get(identity, 0) >= TTL:
                return player_id, expected
    return None


def verify_one_profile(state, now, budget, secret, save):
    """Spend at most one of the daily ranking requests on verifying a full name."""
    if budget.get("profile_count", 0) >= 1:
        return False
    candidate = profile_candidate(state, now)
    if candidate is None:
        return False
    player_id, expected = candidate
    identity = str(player_id)
    ts = now.timestamp()
    budget.update(count=budget["count"] + 1, profile_count=1, last=ts)
    attempts = state.setdefault("ranking_profile_attempts", {})
    for old in [old for old, seen in attempts.items() if ts - seen >= TTL]:
        del attempts[old]
    attempts[identity] = ts
    save(state)
    result = "unverified"
    try:
        response = requests.get(f"{PLAYER_URL}/{player_id}", headers={"Authorization": "Bearer " + secret},
                                timeout=10, allow_redirects=False)
        response.raise_for_status()
        remaining = response.headers.get("X-Quota-Remaining")
        if isinstance(remaining, str) and remaining.isdigit() and int(remaining) <= 10:
            budget["blocked_until"] = ts + 86400
        payload = response.json()
        data = payload.get("data") if isinstance(payload, dict) and payload.get("success") is True else None
        if isinstance(data, dict) and type(data.get("id")) is int and data["id"] == player_id:
            name = data.get("name")
            if isinstance(name, str) and key(name) == expected:
                state.setdefault("ranking_profile_names", {})[identity] = name
                result = "verified"
            elif isinstance(name, str) and abbreviated_key(name):
                result = "abbreviated"
            else:
                result = "name_mismatch"
    except (requests.RequestException, ValueError) as error:
        result = "unavailable"
        status = getattr(getattr(error, "response", None), "status_code", None)
        if status in (401, 403, 429):
            budget["blocked_until"] = ts + 86400
    print("TENNIS_RANKING metadata profile", result)
    save(state)
    return True

def valid_page_order(previous, page):
    seen = {player_identity(row) for row in previous}
    rank = previous[-1]["rank"] if previous else 0
    for row in page:
        identity = player_identity(row)
        if identity in seen or row["rank"] < rank:
            return False
        seen.add(identity)
        rank = row["rank"]
    return True


def player_identity(row):
    player_id = row.get("player_id")
    return ("id", player_id) if type(player_id) is int and player_id > 0 else ("name", key(row["name"]))


def restore_atp_checkpoint(state, checkpoint, checkpoint_at, now):
    """Restore a recent verified partial ATP ranking without replacing current data."""
    cache = state.get("ranking_cache_v3", {})
    current = cache.get("atp", {})
    rows = checkpoint.get("ranking_cache_v3", {}).get("atp", {}).get("work", [])
    if not isinstance(rows, list) or not rows or len(rows) > TARGET:
        return 0
    if not 0 <= (now - checkpoint_at).total_seconds() < TTL:
        return 0
    if ranking_source(state, "atp", now) is not None or len(current.get("work", [])) >= len(rows):
        return 0
    # Older pages validated every row, but did not guarantee unique identities
    # or global sort order. The matcher already rejects ambiguous identities.
    if not all(map(valid_player, rows)):
        return 0
    entry = state.setdefault("ranking_cache_v3", {}).setdefault("atp", {})
    entry.update(work=rows, work_started_ts=checkpoint_at.timestamp(),
                 work_fetched_at=checkpoint_at.isoformat(), next_offset=len(rows))
    state.setdefault("ranking_budget", {})["next_tour"] = "atp"
    return len(rows)


def ranking_tour(match):
    tour = str(match.get("tour") or "").strip().lower()
    if tour == "challenger":
        players = match.get("players")
        if isinstance(players, dict):
            circuits = {player.get("tour") for side in ("p1", "p2")
                        if isinstance(player := players.get(side), dict)
                        and player.get("tour") in ("atp", "wta")}
            if len(circuits) == 1:
                return circuits.pop()
            if circuits:
                return "unknown"
        return "atp"
    if tour in ("challenger men", "atp challenger"):
        return "atp"
    if tour in ("challenger women","wta challenger"):
        return "wta"
    return tour if tour in ("atp", "wta") else "unknown"


def ranking_source(state, tour, now):
    entry = state.get("ranking_cache_v3", {}).get(tour, {})
    ts = now.timestamp()
    if entry.get("fetched_at") and ts - entry.get("completed_ts", 0) < TTL * 2:
        return entry["rows"], entry["fetched_at"], False
    if entry.get("work_fetched_at") and ts - entry.get("work_started_ts", 0) < TTL:
        return entry["work"], entry["work_fetched_at"], True
    return None


def index_players(rows, profile_names=None):
    index = {}
    profile_names = profile_names or {}
    for row in rows:
        if isinstance(row, dict):
            names = {key(row.get("name")), key(profile_names.get(str(row.get("player_id"))))}
            for name in names - {()}:
                index.setdefault(name, []).append(row)
    return index


def match_player(index, player_key):
    candidates = index.get(player_key, ()) if player_key else ()
    if len(candidates) != 1:
        return None, "ambiguous" if candidates else "missing"
    row = candidates[0]
    if not valid_player(row):
        return None, "invalid_ranking"
    return {"rank": row["rank"], "points": row["points"]}, "matched"


def live_ranking_pair(match, tour, keys, now):
    """Read verified singles rankings attached to the two live players."""
    players = match.get("players")
    if not isinstance(players, dict):
        return None
    rankings = []
    checked_at = []
    ids = set()
    for side, expected in zip(("p1", "p2"), keys):
        player = players.get(side)
        if not isinstance(player, dict) or player.get("tour") != tour or player.get("is_doubles_team") is True:
            return None
        player_id = player.get("id")
        if type(player_id) is not int or player_id <= 0 or player_id in ids or key(player.get("name")) != expected:
            return None
        rank = player.get("ranking")
        points = player.get("ranking_points")
        checked = stamp(player.get("ranking_checked_at"))
        if (player.get("ranking_status") != "ranked" or type(rank) is not int or rank <= 0
                or type(points) is not int or points < 0
                or checked is None or not 0 <= (now - checked).total_seconds() < TTL):
            return None
        rankings.append({"rank": rank, "points": points})
        checked_at.append(checked)
        ids.add(player_id)
    return rankings, min(checked_at).isoformat()


def ranking_coverage(state, matches_and_names, now):
    """Count matches and the number affected by each reason."""
    indexes = {}
    for tour in ("atp", "wta"):
        source = ranking_source(state, tour, now)
        if source is not None:
            indexes[tour] = index_players(source[0], state.get("ranking_profile_names"))

    coverage = {}
    for match, names in matches_and_names:
        tour = ranking_tour(match)
        counts = coverage.setdefault(tour, {"matches": 0, "matched_2": 0, "matched_1": 0,
                                            "matched_0": 0, "reasons": Counter()})
        counts["matches"] += 1
        keys = [key(name) for name in (names or ())]
        if tour == "unknown":
            reasons = ["unsupported_tour"]
        elif len(keys) != 2 or (keys[0] and keys[0] == keys[1]):
            reasons = ["invalid_pair"]
        elif all(keys) and live_ranking_pair(match, tour, keys, now) is not None:
            reasons = ["matched", "matched"]
        elif tour not in indexes:
            reasons = ["cache_unavailable"]
        else:
            reasons = [match_player(indexes[tour], player_key)[1] for player_key in keys]
        counts[f"matched_{reasons.count('matched')}"] += 1
        counts["reasons"].update(set(reasons) - {"matched"})
    return coverage


def report_live_coverage(state, matches_and_names, now):
    print("TENNIS_RANKING metadata live_coverage",
          json.dumps(ranking_coverage(state, matches_and_names, now), sort_keys=True))


def name_format_diagnostics(rows, names):
    """Compare possible name formats without using them to enrich alerts."""
    def initials(parts):
        return {(part, tuple(sorted(other[0] for i, other in enumerate(parts) if i != j)))
                for j, part in enumerate(parts) if len(part) >= 3 and len(parts) >= 2}

    def paths(value):
        bare = re.sub(r"\s*\([A-Za-z]{2,3}\)\s*$", "", value)
        parts = key(bare)
        return parts, "".join(parts)

    names = {name for name in names if isinstance(name, str) and key(name)}
    exact = index_players(rows)
    compact = Counter()
    initial = Counter()
    tokens = set()
    ranking_initials = 0
    for row in rows:
        parts, joined = paths(row["name"])
        compact[joined] += 1
        initial.update(initials(parts))
        tokens.update(part for part in parts if len(part) >= 3)
        ranking_initials += any(len(part) == 1 for part in parts)

    result = Counter(sample_players=len(names), cache_names_with_initials=ranking_initials)
    for name in names:
        parts, joined = paths(name)
        result["sample_names_with_initials"] += any(len(part) == 1 for part in parts)
        result["exact_matches"] += match_player(exact, key(name))[0] is not None
        result["compact_unique_candidates"] += compact[joined] == 1
        result["initial_unique_candidates"] += any(initial[k] == 1 for k in initials(parts))
        result["players_sharing_long_token"] += bool(tokens.intersection(parts))
    return result


def stored_alert_coverage(state, now):
    """Use the same matcher on up to 30 unique recent, dated alerts."""
    from datetime import timedelta
    from tennis_history_report import deciding_set_tour

    recent = []
    cutoff = now - timedelta(days=7)
    for row in state.get("telegram_alerts", {}).values():
        if not isinstance(row, dict) or not row.get("message_id") or not row.get("match_id"):
            continue
        when = stamp(row.get("created_at"))
        names = row.get("players")
        if when and cutoff <= when <= now and isinstance(names, list) and len(names) == 2:
            recent.append((when, row, names))
    matches = {}
    for _, row, names in sorted(recent, key=lambda item: item[0], reverse=True):
        mid = str(row["match_id"])
        if mid in matches:
            continue
        if ranking_tour(row) == "unknown":
            row = dict(row, tour=deciding_set_tour(row))
        matches[mid] = (row, names)
        if len(matches) == 30:
            break
    caches = {}
    formats = {}
    for tour in ("atp", "wta"):
        source = ranking_source(state, tour, now)
        if source is None:
            caches[tour] = {"available": False}
        else:
            rows, as_of, partial = source
            caches[tour] = {"available": True, "positions": len(rows), "as_of": as_of, "partial": partial}
            formats[tour] = name_format_diagnostics(
                rows, (name for row, names in matches.values() if ranking_tour(row) == tour for name in names),
            )
    return {"cache": caches, "sample_size": len(matches),
            "verified_profile_names": len(state.get("ranking_profile_names", {})),
            "by_tour": ranking_coverage(state, matches.values(), now), "name_formats": formats}


def enrich(state, match, names, favorite, now, save):
    tour = ranking_tour(match)
    if tour == "unknown":
        print("TENNIS_RANKING name_match unknown unsupported_tour")
        return "", None
    keys = [key(name) for name in names]
    if len(keys) != 2 or not all(keys) or keys[0] == keys[1]:
        return "", None
    live_rankings = live_ranking_pair(match, tour, keys, now)
    if live_rankings is not None:
        found, fetched_at = live_rankings
        partial = False
        provider = "LiveTennisAPI"
        provider_site = "livetennisapi.com"
        match_status = "matched_live"
    else:
        source = ranking_source(state, tour, now)
        if source is None:
            print("TENNIS_RANKING name_match", tour, "cache_unavailable")
            return "", None
        rows, fetched_at, partial = source
        index = index_players(rows, state.get("ranking_profile_names"))
        found = []
        for player_key in keys:
            ranking, reason = match_player(index, player_key)
            if ranking is None:
                print("TENNIS_RANKING name_match", tour, reason)
                return "", None
            found.append(ranking)
        provider = "SportStatsAPI"
        provider_site = "sportstatsapi.com"
        match_status = "matched_partial" if partial else "matched"
    gap = abs(found[0]["rank"] - found[1]["rank"])
    points = abs(found[0]["points"] - found[1]["points"])
    better = found[favorite]["rank"] < found[1-favorite]["rank"] if favorite in (0,1) else None
    print("TENNIS_RANKING name_match", tour, match_status)
    snapshot = dict(tour=tour, players=found, gap=gap, points_gap=points, favorite_better=better,
                    fetched_at=fetched_at, partial=partial, source=provider)
    label = tour.upper() + (" (parziale)" if partial else "")
    text = "\n\n📊 Ranking " + label + "\n" + "\n".join(f"{n}: n. {r['rank']} ({r['points']} pt)" for n,r in zip(names,found))
    text += f"\nDifferenza: {gap} posizioni, {points} punti"
    if better is not None:
        text += "\nFavorito meglio classificato: " + ("SÌ" if better else "NO")
    return text + f"\nFonte: {provider} ({provider_site})", snapshot
