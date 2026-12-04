"""T5 eligibility and verified live match-winner prices shared with T1."""

import re
from datetime import timedelta
from math import isfinite

from tennis_form import stamp


LIVE_MARKET = "67"
MAX_AGE = timedelta(seconds=90)


def eligible(odd, favorite, first):
    return type(odd) in (int, float) and isfinite(odd) and 1.61 <= odd <= 1.80 and favorite in (0, 1) and first == 1 - favorite


def check_live_quote(matches, names, side, scores, kickoff, score_observed_at, now, name_matches):
    start = stamp(kickoff)
    if not start:
        return None, "scheduled_time_missing"
    if not timedelta(0) <= now - score_observed_at <= MAX_AGE:
        return None, "score_timestamp_invalid"

    candidates = []
    name_matches_count = 0
    for row in matches:
        if not isinstance(row, dict) or row.get("in_play") is not True:
            continue
        a, b = row.get("home"), row.get("away")
        for order in (names, names[::-1]):
            if not (name_matches(a, order[0]) and name_matches(b, order[1])):
                continue
            name_matches_count += 1
            scheduled = stamp(row.get("kickoff_utc"))
            if (scheduled and row.get("kickoff_estimated") is not True
                    and row.get("kickoff_known") is not False
                    and abs(start - scheduled) <= timedelta(minutes=45)):
                candidates.append((row, order))
    if not name_matches_count:
        return None, "players_not_matched"
    if not candidates:
        return None, "kickoff_not_verified"
    if len(candidates) != 1:
        return None, "fixture_ambiguous"
    row, order = candidates[0]
    score = row.get("score")
    expected = [f"{a}-{b}" for a, b in zip(*(scores if order == names else scores[::-1]))]
    if row.get("stale") is True or not row.get("id"):
        return None, "fixture_not_current"
    if not isinstance(score, str) or not re.fullmatch(r"\d+-\d+(,\d+-\d+){0,4}", score):
        return None, "score_missing_or_format"
    if score.split(",") != expected:
        return None, "score_mismatch"

    groups = row.get("group_status")
    group = groups.get(LIVE_MARKET) if isinstance(groups, dict) else None
    polled = stamp(group.get("polled_at")) if isinstance(group, dict) else None
    if not polled:
        return None, "market_timestamp_missing"
    if group.get("stale") is True or not timedelta(0) <= now - polled <= MAX_AGE:
        return None, "market_timestamp_invalid"

    quotes = row.get("quotes")
    if not isinstance(quotes, list):
        return None, "market_quotes_missing"
    prices = {}
    rejected = set()
    name_variant = False
    for quote in quotes:
        if not isinstance(quote, dict) or str(quote.get("group_id")) != LIVE_MARKET:
            continue
        if quote.get("phase") != "inplay":
            rejected.add("market_phase_missing" if not quote.get("phase") else "market_not_live")
            continue
        if quote.get("period"):
            rejected.add("market_has_period")
            continue
        # The tennis group ID identifies the match-winner market; its display
        # name can vary. The phase and period still distinguish live prices.
        name_variant |= str(quote.get("group_name", "")).strip().lower() != "to win match"
        label = quote.get("label") or quote.get("side")
        positions = [i for i, name in enumerate(names) if isinstance(label, str) and name_matches(label, name)]
        if (len(positions) != 1 or positions[0] in prices or quote.get("suspended", False) is not False
                or quote.get("active", True) is not True):
            return None, "selection_unverified_or_suspended"
        price = quote.get("odds_dec")
        if type(price) not in (int, float) or not isfinite(price) or price <= 1:
            return None, "price_invalid"
        prices[positions[0]] = price
    if len(prices) != 2:
        return None, rejected.pop() if len(rejected) == 1 else "market_incomplete"
    return {
        "odds": prices[side], "provider": "MoviOdds", "group_id": LIVE_MARKET,
        "fixture_id": str(row["id"]), "score": ",".join(f"{a}-{b}" for a, b in zip(*scores)),
        "polled_at": polled.isoformat(), "observed_at": now.isoformat(),
    }, "verified_name_variant" if name_variant else "verified"


def live_quote(matches, names, side, scores, kickoff, score_observed_at, now, name_matches):
    quote, _ = check_live_quote(matches, names, side, scores, kickoff, score_observed_at, now, name_matches)
    return quote


def quote_text(quote):
    return ("Quota live sfavorito (bet365): " + f"{quote['odds']:.2f}"
            if quote else "Quota live sfavorito: non disponibile")


def telegram_label(quote):
    return "\n\n🎯 T5 – Conferma dello sfavorito (Shadow)\n" + quote_text(quote)


def quote_statistics(rows):
    from tennis_history_report import outcome

    quoted = []
    for row in rows:
        quote = row.get("t1_live_quote")
        price = quote.get("odds") if isinstance(quote, dict) else None
        if (type(price) in (int, float) and isfinite(price) and price > 1
                and quote.get("provider") == "MoviOdds" and stamp(quote.get("polled_at"))):
            quoted.append((outcome(row), price))
    settled = [(result, price) for result, price in quoted if result in ("success", "failure")]
    return {
        "alerts": len(rows), "quoted": len(quoted), "priced_verified": len(settled),
        "roi_pct": 100 * sum(price - 1 if result == "success" else -1 for result, price in settled) / len(settled)
        if settled else None,
    }


def report(state):
    from tennis_history_report import summary

    rows = [r for r in state.get("telegram_alerts", {}).values() if r.get("message_id")
            and r.get("alert_type") == "favorito_primo_set" and r.get("t5_shadow") is True]
    stats = summary(rows)
    wins, losses = stats["success"], stats["failure"]
    stats.update(verified=wins + losses, break_even=(wins + losses) / wins if wins else None)
    return {**stats, **quote_statistics(rows)}
