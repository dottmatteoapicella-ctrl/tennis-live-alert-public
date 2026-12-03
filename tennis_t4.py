"""Pre-match T4 signals and result follow-up using verified singles data."""

import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from math import isfinite
from zoneinfo import ZoneInfo

import requests

import telegram_channel
import tennis_rankings
import tennis_t4_live
from tennis_form import stamp


STRATEGY = "t4_prematch"
MATCHES_URL = "https://api.sportstatsapi.com/api/v1/tennis/matches"
TOURS = {"atp", "wta", "challenger", "challenger men", "challenger women", "atp challenger", "wta challenger"}
NEUTRAL = {"retired", "retirement", "walkover", "cancelled", "canceled", "abandoned"}
WINDOW = timedelta(hours=12)
FIXTURE_TIME_TOLERANCE = timedelta(minutes=30)
QUOTE_MAX_AGE = timedelta(minutes=30)
ROME = ZoneInfo("Europe/Rome")


def status(match):
    return str(match.get("status_code") or match.get("status") or "").strip().lower()


def players(match):
    if not isinstance(match, dict) or match.get("discipline") != "singles":
        return None
    pair = [match.get("competitor1"), match.get("competitor2")]
    if not all(isinstance(p, dict) and type(p.get("id")) is int and p["id"] > 0 for p in pair):
        return None
    return pair if pair[0]["id"] != pair[1]["id"] else None


def request(state, now, save, kind, match_id=None, params=None):
    secret = os.environ.get("SPORTSTATS_API_KEY", "").strip()
    limits = {"history": 6, "result": 4}
    budget = state.setdefault("t4_budget", {})
    day, ts = now.date().isoformat(), now.timestamp()
    if budget.get("day") != day:
        budget.clear()
        budget.update(day=day, history=0, result=0)
    if (not secret or budget.get("blocked") or budget[kind] >= limits[kind]
            or budget["history"] + budget["result"] >= 8
            or ts - budget.get("last", 0) < 60
            or ts < state.get("ranking_budget", {}).get("blocked_until", 0)):
        return None, "budget_or_key"

    budget[kind] += 1
    budget["last"] = ts
    save(state)
    url = f"{MATCHES_URL}/{match_id}" if match_id else MATCHES_URL
    try:
        response = requests.get(url, params=params, headers={"Authorization": f"Bearer {secret}"},
                                timeout=8, allow_redirects=False)
        remaining = response.headers.get("X-Quota-Remaining")
        if response.status_code in (401, 403, 429) or (str(remaining).isdigit() and int(remaining) <= 10):
            budget["blocked"] = True
            save(state)
        if response.status_code != 200:
            return None, f"http_{response.status_code}"
        payload = response.json()
    except (requests.RequestException, ValueError):
        return None, "request_failed"
    if not isinstance(payload, dict) or payload.get("success") is not True:
        return None, "invalid_payload"
    return payload, "ok"


def market_candidates(state, board, now):
    from tennis_bot_nuovo import normalized, pair_key, winner_quotes

    indexes = {}
    for tour in ("atp", "wta"):
        source = tennis_rankings.ranking_source(state, tour, now)
        checked = stamp(source[1]) if source else None
        if checked and timedelta(0) <= now - checked <= timedelta(seconds=tennis_rankings.TTL):
            indexes[tour] = (tennis_rankings.index_players(source[0], state.get("ranking_profile_names")), source[1])

    sent = {r.get("t4_odds_id") for r in state["telegram_alerts"].values() if r.get("alert_type") == STRATEGY}
    counts = Counter()
    candidates, needs_ranking = [], []
    for row in board:
        if not isinstance(row, dict) or row.get("in_play") is not False:
            continue
        start = stamp(row.get("kickoff_utc"))
        fixture_id = str(row.get("id") or "")
        names = [row.get("home"), row.get("away")]
        if (not fixture_id or fixture_id in sent or not start or not now < start <= now + WINDOW
                or row.get("kickoff_estimated") is True or row.get("kickoff_known") is False
                or not all(isinstance(n, str) and n.strip() and "/" not in n and "&" not in n for n in names)
                or not pair_key(*names)):
            continue
        league = str(row.get("league") or "").strip()
        words = league.lower().split()
        # MoviOdds labels the professional tennis categories in the league name.
        if not words or words[0] not in ("atp", "wta", "challenger") or set(words) & {"doubles", "md", "wd", "xd"}:
            continue
        counts["window"] += 1
        groups = row.get("group_status")
        market = groups.get("83") if isinstance(groups, dict) else None
        polled = stamp(market.get("polled_at")) if isinstance(market, dict) else None
        if (row.get("stale") is True or not polled or market.get("stale") is True
                or not timedelta(0) <= now - polled <= QUOTE_MAX_AGE):
            counts["quote_unverified"] += 1
            continue
        quotes = row.get("quotes")
        if not isinstance(quotes, list):
            continue
        usable = [q for q in quotes if isinstance(q, dict) and str(q.get("group_id")) == "83"
                  and q.get("suspended", False) is False]
        if len(usable) != 2:
            continue
        item = winner_quotes({**row, "quotes": usable})
        if not item:
            continue
        _, info = item
        prices = [info["odds"][normalized(n)] for n in names]
        if not all(isfinite(q) and q > 1 for q in prices) or not 1.01 <= min(prices) <= 1.80:
            continue
        favorite = prices.index(min(prices))
        tour = "wta" if "wta" in words or "women" in words else "atp"
        candidate = dict(fixture_id=fixture_id, start=start, names=names, prices=prices,
                         favorite=favorite, league=league, polled=polled, tour=tour)
        index, ranked_at = indexes.get(tour, ({}, None))
        entries = [index.get(tennis_rankings.key(n), []) for n in names]
        if any(len(found) != 1 or not tennis_rankings.valid_player(found[0]) for found in entries):
            counts["ranking_identity_unverified" if index else "ranking_cache_unavailable"] += 1
            needs_ranking.append(candidate)
            continue
        ranks = [found[0]["rank"] for found in entries]
        ids = [found[0].get("player_id") for found in entries]
        if not all(type(pid) is int and pid > 0 for pid in ids) or ids[0] == ids[1]:
            counts["ranking_player_id_unverified"] += 1
            needs_ranking.append(candidate)
            continue
        if ranks[favorite] <= ranks[1 - favorite]:
            continue
        candidates.append({**candidate, "ids": ids, "ranks": ranks, "ranked_at": ranked_at,
                           "provider": "SportStatsAPI"})
    return candidates, needs_ranking, counts


def verify_history(payload, candidate, now):
    rows, meta = payload.get("data"), payload.get("meta")
    if (not isinstance(rows, list) or not isinstance(meta, dict) or meta.get("warnings")
            or meta.get("has_more") is True or type(meta.get("total")) is not int
            or meta["total"] != len(rows) or meta.get("offset") not in (0, None)):
        return None, "incomplete_history"

    favorite = candidate["ids"][candidate["favorite"]]
    matches, results, unresolved, seen = [], [], [], set()
    for row in rows:
        pair = players(row)
        if pair is None or favorite not in [p["id"] for p in pair]:
            return None, "player_filter_unverified"
        mid, start = row.get("id"), stamp(row.get("start_at"))
        if type(mid) is not int or mid <= 0 or mid in seen or not start:
            return None, "invalid_history"
        seen.add(mid)
        if (set(candidate["ids"]) == {p["id"] for p in pair}
                and abs(start - candidate["start"]) <= FIXTURE_TIME_TOLERANCE):
            matches.append(row)
        if start >= now or status(row) in NEUTRAL:
            continue
        flags = [p.get("winner") for p in pair]
        if (status(row) != "finished" or not all(type(flag) is bool for flag in flags)
                or flags[0] == flags[1]):
            unresolved.append(start)
            continue
        results.append((start, pair[flags.index(True)]["id"] == favorite))

    if (len(matches) != 1 or status(matches[0]) not in {"scheduled", "ns"}
            or str(matches[0].get("tour") or "").lower() not in TOURS
            or tennis_rankings.ranking_tour(matches[0]) != candidate["tour"]):
        return None, "fixture_unverified"
    results.sort(reverse=True)
    recent = results[:10]
    if (len(recent) < 10 or len({start for start, _ in recent}) != 10
            or any(t >= recent[-1][0] for t in unresolved)):
        return None, "incomplete_history"
    if sum(not won for _, won in recent) < 6:
        return None, "form_rejected"
    return (matches[0], [won for _, won in recent]), "qualified"


def scan(state, board, now, dry_run, chat_id, send, save, live_key=None):
    candidates, needs_ranking, counts = market_candidates(state, board, now)
    stats = state.setdefault("t4_scan", {})
    if stats.get("day") != now.date().isoformat():
        stats.clear()
        stats.update(day=now.date().isoformat(), attempts={})
    attempts = stats["attempts"]
    cutoff = (now - timedelta(hours=2)).isoformat()
    if needs_ranking and not dry_run and live_key:
        fixtures, reason = tennis_t4_live.upcoming(state, live_key, now, save)
        counts[reason] += 1
        candidates.extend(tennis_t4_live.recover_rankings(
            needs_ranking, fixtures, now, FIXTURE_TIME_TOLERANCE, counts,
        ))
    due = [c for c in candidates if attempts.get(c["fixture_id"], "") <= cutoff]
    counts["candidates"] = len(candidates)
    if due and not dry_run:
        candidate = min(due, key=lambda c: (attempts.get(c["fixture_id"], ""), c["start"]))
        favorite = candidate["favorite"]
        player_id = candidate["ids"][favorite]
        result = None
        if candidate["provider"] == "LiveTennisAPI":
            payload, reason = tennis_t4_live.fetch(state, live_key, now, save, "t4_history", "history/matches", {
                "player": player_id, "draw": "singles", "from": (now - timedelta(days=120)).isoformat(),
                "to": now.isoformat(), "limit": 100,
            })
            if payload is not None:
                form, reason = tennis_t4_live.form(payload, player_id, now)
                if form is not None:
                    result = candidate["fixture"], form
        else:
            payload, reason = request(state, now, save, "history", params={
                "team_id": player_id, "discipline": "singles",
                "date_from": (now - timedelta(days=120)).date().isoformat(),
                "date_to": candidate["start"].date().isoformat(), "limit": 100,
            })
            if payload is not None:
                result, reason = verify_history(payload, candidate, now)
        if reason not in ("budget_or_key", "live_budget_or_key"):
            attempts[candidate["fixture_id"]] = now.isoformat()
            save(state)
        if result and publish(state, candidate, *result, chat_id, send, save):
            counts["sent"] += 1
        counts[reason] += 1
    print("TENNIS_T4_CYCLE:", dict(counts))


def publish(state, candidate, fixture, form, chat_id, send, save):
    now = datetime.now(timezone.utc)
    start = min(candidate["start"], stamp(fixture["start_at"]))
    match_id = fixture["id"]
    provider = candidate["provider"]
    live = provider == "LiveTennisAPI"
    stored_id = str(match_id) if live else f"sportstats:{match_id}"
    alert_id = f"{stored_id}:T4"
    if (alert_id in state["telegram_alerts"] or not now < start <= now + WINDOW
            or now - candidate["polled"] > QUOTE_MAX_AGE):
        return False
    names, prices, ranks = candidate["names"], candidate["prices"], candidate["ranks"]
    favorite = candidate["favorite"]
    surface = str(fixture.get("surface") or "").strip()
    kickoff = start.astimezone(ROME).strftime("%d/%m alle %H:%M")
    lines = [f"🎾 TENNIS T4 · {candidate['league']}", f"{names[0]} vs {names[1]}",
             f"Inizio previsto: {kickoff} (ora italiana)", ""]
    if surface:
        lines.append(f"Superficie: {surface}")
    from tennis_bot_nuovo import pair_key
    pair = pair_key(*names)
    if any(row.get("alert_type") == STRATEGY and pair_key(*row["players"]) == pair
           and abs(stamp(row["scheduled_time"]) - start) <= FIXTURE_TIME_TOLERANCE
           for row in state["telegram_alerts"].values()):
        return False
    site = "livetennisapi.com" if live else "sportstatsapi.com"
    lines.extend(["💰 QUOTE PRE-MATCH", *(f"{name}: {q:.2f}" for name, q in zip(names, prices)),
                  f"Ranking: {names[0]} n. {ranks[0]} · {names[1]} n. {ranks[1]}",
                  f"Favorito: {names[favorite]} · ultime 10: {sum(form)}V–{10 - sum(form)}S",
                  f"Esito positivo se vince {names[1 - favorite]} (sfavorito).",
                  f"Quote: bet365 via MoviOdds · Dati: {provider} (https://{site})"])
    message = "\n".join(lines)
    try:
        message_id = send(chat_id, message)
    except (requests.RequestException, ValueError, RuntimeError):
        print("TENNIS_T4_DELIVERY: primary_failed")
        return False
    if type(message_id) is not int or message_id <= 0:
        return False
    record = dict(match_id=stored_id, t4_match_id=match_id, t4_odds_id=candidate["fixture_id"],
                  t4_player_ids=candidate["ids"], alert_type=STRATEGY, players=names, favorite_idx=favorite,
                  message_id=message_id, text=message, finalized=False, created_at=now.isoformat(),
                  scheduled_time=start.isoformat(), tour=candidate["tour"], surface=surface,
                  ranking=dict(players=[{"rank": rank} for rank in ranks], gap=abs(ranks[0] - ranks[1]),
                               source=provider, fetched_at=candidate["ranked_at"]),
                  t4_prices=prices, t4_form=form,
                  t4_quote_polled_at=candidate["polled"].isoformat())
    state["telegram_alerts"][alert_id] = record
    save(state)
    if telegram_channel.publish(record, chat_id, send):
        save(state)
    return True


def follow_up(state, now, token, chat_id, send, save):
    alerts = [r for r in state["telegram_alerts"].values()
              if r.get("alert_type") == STRATEGY and not r.get("finalized")]
    for row in alerts:
        if not row.get("channel_message_id") and now < stamp(row["scheduled_time"]):
            if telegram_channel.publish(row, chat_id, send):
                save(state)
            break
    cutoff = (now - timedelta(hours=2)).isoformat()
    due = [r for r in alerts if (r["match_id"].startswith("sportstats:")
                                and now - stamp(r["scheduled_time"]) >= timedelta(hours=2)
                                and r.get("t4_result_attempt", "") <= cutoff)]
    if not due:
        return
    record = min(due, key=lambda r: (r.get("t4_result_attempt", ""), r["scheduled_time"]))
    payload, reason = request(state, now, save, "result", match_id=record["t4_match_id"])
    if reason == "budget_or_key":
        return
    record["t4_result_attempt"] = now.isoformat()
    save(state)
    if payload is None:
        print("TENNIS_T4_RESULT:", reason)
        return
    match = payload.get("data")
    pair = players(match)
    if (pair is None or match.get("id") != record["t4_match_id"]
            or {p["id"] for p in pair} != set(record["t4_player_ids"])):
        return
    current = status(match)
    flags = [p.get("winner") for p in pair]
    neutral = current in NEUTRAL
    if neutral:
        marker = "⚪ ESITO NEUTRO — RITIRO, FORFAIT O ANNULLAMENTO"
        body = record["text"] + "\n\n" + marker
    elif current == "finished" and all(type(flag) is bool for flag in flags) and flags[0] != flags[1]:
        winner = record["t4_player_ids"].index(pair[flags.index(True)]["id"])
        marker = "❌ PRONOSTICO NON CONFERMATO" if winner == record["favorite_idx"] else "✅ PRONOSTICO CONFERMATO"
        body = record["text"] + "\n\n" + marker + "\n🏆 Vincitore: " + record["players"][winner]
    else:
        return
    try:
        response = requests.post(f"https://api.telegram.org/bot{token}/editMessageText",
                                 data={"chat_id": chat_id, "message_id": record["message_id"], "text": body},
                                 timeout=8, allow_redirects=False)
        result = response.json()
        if not (isinstance(result, dict) and (result.get("ok") is True
                or (response.status_code == 400 and "message is not modified" in str(result.get("description", "")).lower()))):
            return
    except (requests.RequestException, ValueError):
        return
    record.update(finalized=True, result_marker=marker)
    if neutral:
        record["neutral_reason"] = "t4_void"
    else:
        record["winner_idx"] = winner
    telegram_channel.queue_final(record, body)
    save(state)
    print("TENNIS_T4_RESULT: finalized")
