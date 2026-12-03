"""Observe opening deciders and simulate a LAY without placing any orders."""

import os
from collections import Counter
from datetime import timedelta, timezone
from decimal import Decimal, InvalidOperation

import requests

from tennis_form import stamp
from tennis_rankings import ranking_tour


ODDS_URL = "https://api.the-odds-api.com/v4/sports/upcoming/odds/"
EXCHANGE = "betfair_ex_uk"
MARKET = "h2h_lay"
DAILY_REQUESTS = 4
MIN_LAY = Decimal("1.40")
MAX_LAY = Decimal("1.60")
COMMISSION = Decimal("0.05")
QUOTE_AGE = timedelta(seconds=45)


def valid_price(value):
    try:
        price = Decimal(str(value))
    except InvalidOperation:
        return None
    return price if price.is_finite() and price > 1 else None


def opening_state(score, p1, p2, observed_at):
    if p1[2] != 0 or p2[2] != 0 or score.get("is_tiebreak") is True:
        return "missed_opening", None
    points = score.get("points")
    if not isinstance(points, list) or len(points) != 2 or any(p is None for p in points):
        return "score_unverified", None
    if [str(point) for point in points] != ["0", "0"]:
        return "missed_opening", None
    accepted_at = stamp(score.get("accepted_at"))
    asserted_at = stamp(score.get("timestamp"))
    if not (accepted_at and asserted_at and accepted_at <= asserted_at <= observed_at
            and observed_at - asserted_at <= QUOTE_AGE
            and score.get("verdict") is None and score.get("stale") is not True):
        return "score_unverified", None
    return "opening", accepted_at


def quote_events(state, now, save):
    secret = os.environ.get("T2_LAY_ODDS_API_KEY", "").strip()
    if not secret:
        return [], "source_unconfigured"
    budget = state.setdefault("t2_lay_budget", {})
    day = now.astimezone(timezone.utc).date().isoformat()
    if budget.get("day") != day:
        budget.update(day=day, calls=0, blocked=False)
    if budget["calls"] >= DAILY_REQUESTS or budget["blocked"]:
        return [], "request_limit"
    budget["calls"] += 1
    save(state)
    try:
        response = requests.get(
            ODDS_URL,
            params={"apiKey": secret, "bookmakers": EXCHANGE, "markets": "h2h", "oddsFormat": "decimal"},
            timeout=6,
            allow_redirects=False,
        )
        if response.status_code in (401, 403, 429):
            budget["blocked"] = True
        if response.status_code != 200:
            return [], "provider_unavailable"
        events = response.json()
    except (requests.RequestException, ValueError):
        return [], "provider_unavailable"
    return (events, "ok") if isinstance(events, list) else ([], "provider_unavailable")


def lay_quote(events, snapshot, observed_at):
    from tennis_bot_nuovo import name_matches

    p1, p2 = snapshot["players"]
    scheduled = stamp(snapshot["scheduled_time"])
    accepted = stamp(snapshot["score_accepted_at"])
    matches = []
    for event in events:
        if not isinstance(event, dict) or not str(event.get("sport_key", "")).startswith("tennis_"):
            continue
        start = stamp(event.get("commence_time"))
        names = event.get("home_team"), event.get("away_team")
        if (start and start <= observed_at and abs(start - scheduled) <= timedelta(hours=2)
                and all(isinstance(name, str) for name in names)
                and ((name_matches(names[0], p1) and name_matches(names[1], p2))
                     or (name_matches(names[0], p2) and name_matches(names[1], p1)))):
            matches.append(event)
    if len(matches) != 1:
        return None, "event_ambiguous" if matches else "event_missing"
    exchanges = matches[0].get("bookmakers")
    exchanges = exchanges if isinstance(exchanges, list) else []
    exchange = [item for item in exchanges if isinstance(item, dict) and item.get("key") == EXCHANGE]
    if len(exchange) != 1 or not isinstance(exchange[0].get("markets"), list):
        return None, "lay_missing"
    markets = [entry for entry in exchange[0]["markets"]
               if isinstance(entry, dict) and entry.get("key") == MARKET]
    if len(markets) != 1 or markets[0].get("suspended") is True or markets[0].get("active") is False:
        return None, "lay_missing"
    market = markets[0]
    time_source = "market" if market.get("last_update") else "bookmaker"
    updated = stamp(market.get("last_update") or exchange[0].get("last_update"))
    if not updated or not max(accepted, observed_at - QUOTE_AGE) <= updated <= observed_at:
        return None, "quote_time_unverified"

    outcomes = market.get("outcomes")
    if not isinstance(outcomes, list):
        return None, "lay_missing"
    favorite = snapshot["players"][snapshot["favorite_idx"]]
    prices = [entry.get("price") for entry in outcomes if isinstance(entry, dict)
              and isinstance(entry.get("name"), str) and name_matches(entry["name"], favorite)]
    price = valid_price(prices[0]) if len(prices) == 1 else None
    if price is None:
        return None, "lay_missing"
    quote = {"price": str(price), "updated_at": updated.isoformat(), "time_source": time_source,
             "exchange": EXCHANGE, "market": MARKET}
    return quote, "in_range" if MIN_LAY <= price <= MAX_LAY else "out_of_range"


def observe(state, live, pair_counts, observed_at, now, save):
    from tennis_bot_nuovo import normalized, pair_key, players_of, resolve_favorite, score_of, set_winner

    records = state.setdefault("t2_lay_shadow", {})
    candidates = []
    for match in live:
        match_id = str(match.get("id") or "")
        score = match.get("score")
        if (not match_id or match_id in records or match.get("format") != "BO3"
                or not isinstance(score, dict) or score.get("sets") != [1, 1]):
            continue
        games = score_of(match)
        names = players_of(match)
        if games is None or len(games[0]) != 3 or names is None:
            continue
        p1, p2 = games
        first, second = set_winner(p1[0], p2[0]), set_winner(p1[1], p2[1])
        if first is None or second is None or first == second:
            continue
        tour = ranking_tour(match)
        if tour == "atp" and str(match.get("tour", "")).lower() == "challenger":
            tour = "challenger"
        info, _ = (resolve_favorite(names, state.get("favorites", {}))
                   if pair_counts.get(pair_key(*names)) == 1 else (None, None))
        favorite = (int(normalized(names[1]) == info["favorite"]) if info else None)
        path = ("won_first" if favorite == first else "lost_first") if favorite is not None else "unknown"
        status, accepted_at = opening_state(score, p1, p2, observed_at)
        start = stamp(match.get("scheduled_time"))
        row = dict(players=list(names), tour=tour, path=path, favorite_idx=favorite,
                   first_set_winner_idx=first, opening=status, observed_at=observed_at.isoformat(),
                   result="pending" if favorite is not None else "unknown")
        records[match_id] = row
        if status != "opening":
            continue
        if favorite is None or start is None or now - observed_at > QUOTE_AGE:
            row["quote_status"] = ("favorite_missing" if favorite is None
                                   else "start_time_missing" if start is None else "score_delayed")
            continue
        row.update(scheduled_time=start.isoformat(), score_accepted_at=accepted_at.isoformat())
        candidates.append(row)

    if not candidates:
        return
    events, status = quote_events(state, now, save)
    for row in candidates:
        if status == "ok":
            row["lay"], row["quote_status"] = lay_quote(events, row, observed_at)
        else:
            row["quote_status"] = status
    save(state)


def settle(state, matches):
    from tennis_bot_nuovo import players_of, score_of, set_winner
    from tennis_telegram_outcomes import result_with_reason, retired_final

    records = state.get("t2_lay_shadow", {})
    for match in matches:
        row = records.get(str(match.get("id"))) if isinstance(match, dict) else None
        if not row or row.get("result") != "pending" or row.get("favorite_idx") not in (0, 1):
            continue
        if tuple(row["players"]) != players_of(match):
            continue
        if match.get("score") is not None and not isinstance(match["score"], dict):
            continue
        if retired_final(match):
            row["result"] = "neutral"
            continue
        result, _ = result_with_reason(match)
        if result is None or result[1] not in ([2, 1], [1, 2]):
            continue
        p1, p2 = score_of(match)
        if set_winner(p1[0], p2[0]) != row["first_set_winner_idx"]:
            row["result"] = "unknown"
            continue
        row["result"] = "loss" if result[0] == row["favorite_idx"] else "win"


def summary(rows):
    counts = Counter(row.get("result", "pending") for row in rows)
    settled = [
        (row, valid_price(row.get("lay", {}).get("price"))) for row in rows
        if row.get("quote_status") == "in_range" and row.get("result") in ("win", "loss")
        and isinstance(row.get("lay"), dict)
    ]
    settled = [(row, price) for row, price in settled if price is not None and MIN_LAY <= price <= MAX_LAY]
    stake = len(settled)
    liability = sum(price - 1 for _, price in settled)
    profit = sum(1 - COMMISSION if row["result"] == "win" else 1 - price for row, price in settled)
    return {
        "matches_observed": len(rows),
        "opening_status": dict(Counter(row["opening"] for row in rows)),
        "quote_status": dict(Counter(row["quote_status"] for row in rows if "quote_status" in row)),
        "observed_outcomes": dict(counts),
        "priced_settled": stake,
        "priced_pending": sum(row.get("quote_status") == "in_range" and row.get("result") == "pending" for row in rows),
        "priced_wins": sum(row["result"] == "win" for row, _ in settled),
        "profit_units": round(float(profit), 4) if stake else None,
        "roi_on_liability_pct": round(float(100 * profit / liability), 2) if stake else None,
    }


def report(state):
    rows = list(state.get("t2_lay_shadow", {}).values())
    return {
        "lay_range": [str(MIN_LAY), str(MAX_LAY)],
        "commission_pct": float(100 * COMMISSION),
        "total": summary(rows),
        "by_tour_and_path": {
            tour: {path: summary([row for row in rows if row["tour"] == tour and row["path"] == path])
                   for path in ("lost_first", "won_first", "unknown")}
            for tour in sorted({row["tour"] for row in rows})
        },
    }
