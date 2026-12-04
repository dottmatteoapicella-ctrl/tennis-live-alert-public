"""Update original Telegram tennis alerts after a verified completed match."""
from datetime import datetime, timezone, timedelta
import requests

import telegram_channel

FINISHED = {"finished", "completed", "complete", "ended", "final", "ft"}

def result_with_reason(match):
    if not isinstance(match, dict):
        return None, "invalid_match"
    outcome = str(match.get("outcome") or "").strip().lower()
    status = str(match.get("status") or "").strip().lower()
    event_status = str(match.get("event_status") or "").strip().lower()
    if outcome and outcome != "completed":
        return None, "outcome_not_completed"
    # Legacy event_status is authoritative unless another field explicitly contradicts it.
    nonfinal = {"live", "inprogress", "in_progress", "scheduled", "notstarted", "not_started", "retired", "cancelled", "canceled", "walkover", "abandoned", "interrupted", "postponed", "suspended", "unresolved"}
    if status and status not in FINISHED and (event_status not in FINISHED or status in nonfinal):
        return None, "status_not_final"
    if event_status and event_status not in FINISHED:
        return None, "event_status_not_final"
    if not (outcome == "completed" or status in FINISHED or event_status in FINISHED):
        return None, "no_final_indicator"
    score = match.get("score")
    if not isinstance(score, dict) or score.get("stale") is True:
        return None, "score_missing_or_stale"
    games = score.get("games")
    if not isinstance(games, list) or len(games) != 2:
        return None, "games_shape"
    try:
        p1, p2 = [int(x) for x in games[0]], [int(x) for x in games[1]]
    except (TypeError, ValueError):
        return None, "games_invalid"
    if not p1 or len(p1) != len(p2) or min(p1 + p2) < 0:
        return None, "games_inconsistent"
    from tennis_bot_nuovo import set_winner
    winners = [set_winner(a, b) for a, b in zip(p1, p2)]
    sets = [winners.count(0), winners.count(1)]
    # No guesses for retirements, incomplete deciding sets, or tied set counts.
    if None in winners or sets[0] == sets[1] or max(sets) < 2:
        return None, "sets_incomplete"
    winner = 0 if sets[0] > sets[1] else 1
    return (winner, sets, " ".join(f"{a}-{b}" for a, b in zip(p1, p2))), "verified"


def result_of(match):
    return result_with_reason(match)[0]


def break_result(record, match):
    from tennis_bot_nuovo import score_of, set_winner
    score = match.get("score") or {}
    if not isinstance(score, dict) or score.get("stale") is True:
        return None
    games = score_of(match)
    idx = record.get("set_idx")
    side = record.get("recovery_idx", record.get("favorite_idx"))
    if not games or not isinstance(idx, int) or idx < 0 or side not in (0,1) or idx >= len(games[0]):
        return None
    a,b = games[side][idx], games[1-side][idx]
    old = record.get("break_score")
    if not isinstance(old,list) or len(old)!=2 or a<old[0] or b<old[1]:
        return None
    # Equal games prove equal net breaks; a set win also proves recovery.
    if a == b or a > b:
        return "success", a, b
    # With an odd game count, server order is unknown. Do not infer recovery.
    if set_winner(a,b) is None:
        return None
    # If the tracked player never won another game, recovery was impossible.
    if a == old[0]:
        return "failure", a, b
    # A skipped intermediate score may have contained a recovery.
    return "unknown", a, b


def update_break(record, match, token, chat_id):
    outcome = break_result(record, match)
    if outcome is None:
        return False
    status,a,b = outcome
    marker = {"success":"✅ BREAK RECUPERATO", "failure":"❌ BREAK NON RECUPERATO",
              "unknown":"⚪ RECUPERO NON VERIFICABILE"}[status]
    body = record["text"]+f"\n\n{marker}\nSet {record['set_idx']+1}: {a}-{b} (favorito-avversario)"
    response = requests.post(f"https://api.telegram.org/bot{token}/editMessageText",
        data={"chat_id":chat_id,"message_id":record["message_id"],
              "text":body},
        timeout=20)
    response.raise_for_status()
    if not response.json().get("ok"):
        raise ValueError("Telegram edit not confirmed")
    record.update(finalized=True, break_outcome=status, result_marker=marker)
    telegram_channel.queue_final(record, body)
    return True


def retired_final(match):
    status = str(match.get("status") or "").strip().lower()
    outcome = str(match.get("outcome") or "").strip().lower()
    event = str(match.get("event_status") or "").strip().lower()
    return (status in FINISHED and outcome == "retired"
            and event in ("retired", "") 
            and (match.get("score") or {}).get("stale") is not True)


def recover_final_sets(state, matches):
    """Fill verified scores for past T2 alerts without editing Telegram."""
    from tennis_bot_nuovo import set_winner

    by_id = {str(match["id"]): match for match in matches if match.get("id") is not None}
    recovered = 0
    for record in state.get("telegram_alerts", {}).values():
        if (record.get("alert_type") != "rimonta_terzo_set" or not record.get("message_id")
                or not record.get("finalized") or record.get("neutral_reason")
                or record.get("final_sets") is not None):
            continue
        match = by_id.get(str(record.get("match_id")))
        if match is None:
            continue
        players = match.get("players") or {}
        if not isinstance(players, dict):
            continue
        pair = [players.get(side) for side in ("p1", "p2")]
        if not all(isinstance(player, dict) for player in pair):
            continue
        if [player.get("name") for player in pair] != record.get("players"):
            continue
        verified = result_of(match)
        if verified is None or verified[0] != record.get("winner_idx"):
            continue
        home, away = match["score"]["games"]
        first = set_winner(int(home[0]), int(away[0]))
        second = set_winner(int(home[1]), int(away[1]))
        if first != record.get("first_set_winner_idx") or first == second:
            continue
        record["final_sets"] = verified[1]
        recovered += 1
    return recovered


def update_from_matches(state, matches, token, chat_id):
    import tennis_form
    tennis_form.observe(state, matches, datetime.now(timezone.utc))
    by_id = {str(m["id"]): m for m in matches if isinstance(m, dict) and m.get("id") is not None}
    updated = 0
    counts = dict(pending=0, missing_match=0, player_mismatch=0, unverified_result=0, invalid_record=0, edit_failed=0)
    for record in state.get("telegram_alerts", {}).values():
        if record.get("finalized") or not record.get("message_id"):
            continue
        counts["pending"] += 1
        match = by_id.get(str(record.get("match_id")))
        if not match:
            counts["missing_match"] += 1
            continue
        # Require the same player order to prevent mismatched match IDs.
        players = match.get("players") or {}
        p1 = (players.get("p1") or {}).get("name")
        p2 = (players.get("p2") or {}).get("name")
        is_t4 = record.get("alert_type") == "t4_prematch"
        sides = None
        if is_t4:
            ids = [(players.get(side) or {}).get("id") for side in ("p1", "p2")]
            stored = record.get("t4_player_ids", [])
            if len(stored) == 2 and ids in (stored, stored[::-1]):
                sides = [stored.index(pid) for pid in ids]
        if (is_t4 and sides is None) or (not is_t4 and [p1, p2] != record.get("players")):
            counts["player_mismatch"] += 1
            continue
        t4_void = is_t4 and (match.get("status") == "cancelled" or
                            (match.get("status") == "completed" and match.get("outcome") in {"retired", "walkover", "default"}))
        if retired_final(match) or t4_void:
            marker = ("⚪ ESITO NEUTRO — RITIRO, FORFAIT O ANNULLAMENTO" if is_t4
                      else "⚪ PARTITA TERMINATA PER RITIRO — ESCLUSA DALLE STATISTICHE")
            body = record["text"]+"\n\n"+marker
            try:
                response = requests.post(f"https://api.telegram.org/bot{token}/editMessageText",
                    data={"chat_id":chat_id,"message_id":record["message_id"],
                          "text":body}, timeout=20)
                response.raise_for_status()
                if not response.json().get("ok"):
                    raise ValueError("Telegram edit not confirmed")
            except (requests.RequestException, ValueError):
                counts["edit_failed"] += 1
                continue
            record.update(finalized=True,result_marker=marker,neutral_reason="t4_void" if is_t4 else "retired")
            telegram_channel.queue_final(record, body)
            if record.get("alert_type") == "break_recovery":
                record["break_outcome"]="neutral"
            updated += 1
            continue
        if record.get("alert_type") == "break_recovery":
            try:
                if update_break(record, match, token, chat_id):
                    updated += 1
                else:
                    counts["unverified_result"] += 1
                    print("Tennis final validation: break_recovery_unverified")
            except (requests.RequestException, ValueError):
                counts["edit_failed"] += 1
            continue
        result, reason = result_with_reason(match)
        if result is None:
            print("Tennis final validation:", reason)
            counts["unverified_result"] += 1
            continue
        winner, sets, games = result
        kind = record.get("alert_type")
        if is_t4:
            winner = sides[winner]
        if kind in ("favorito_primo_set", "t4_prematch"):
            favorite = record.get("favorite_idx")
            if favorite not in (0, 1):
                counts["invalid_record"] += 1
                continue
            success = winner != favorite
        elif kind == "rimonta_terzo_set":
            first = record.get("first_set_winner_idx")
            if first not in (0, 1):
                counts["invalid_record"] += 1
                continue
            success = winner == first
        else:
            counts["invalid_record"] += 1
            continue
        marker = "✅ PRONOSTICO CONFERMATO" if success else "❌ PRONOSTICO NON CONFERMATO"
        scores = "" if is_t4 else ("\n🏁 RISULTATO FINALE: " + f"{sets[0]}-{sets[1]} set" + "\n🎾 Set: " + games)
        body = (record["text"] + "\n\n" + marker + scores +
                "\n🏆 Vincitore: " + record["players"][winner])
        try:
            response = requests.post(
                f"https://api.telegram.org/bot{token}/editMessageText",
                data={"chat_id": chat_id, "message_id": record["message_id"], "text": body},
                timeout=20,
            )
            response.raise_for_status()
            if not response.json().get("ok"):
                raise ValueError("Telegram edit not confirmed")
        except (requests.RequestException, ValueError) as exc:
            counts["edit_failed"] += 1
            print("Aggiornamento Telegram tennis fallito:", record.get("match_id"), type(exc).__name__)
            continue
        record["winner_idx"] = winner
        if kind == "rimonta_terzo_set":
            record["final_sets"] = sets
        record["finalized"] = True
        record["result_marker"] = marker
        telegram_channel.queue_final(record, body)
        updated += 1
    telegram_channel.sync_finals(state, token, chat_id)
    print("Diagnostica esiti tennis:", " ".join(f"{k}={v}" for k, v in counts.items()), f"updated={updated}")
    print("Alert tennis aggiornati con finale:", updated)
    return updated


def favorite_statistics(state):
    """Count unique alerted matches with an explicitly known pre-match favorite."""
    groups = {}
    for record in state.get("telegram_alerts", {}).values():
        if record.get("alert_type") != "favorito_primo_set" or not record.get("message_id"):
            continue
        match_id = record.get("match_id")
        if match_id is None:
            continue
        groups.setdefault(str(match_id), []).append(record)
    wins = losses = pending = unknown = neutral = 0
    for records in groups.values():
        outcomes = set()
        for record in records:
            favorite = record.get("favorite_idx")
            if not record.get("finalized") or favorite not in (0, 1):
                continue
            winner = record.get("winner_idx")
            if winner in (0, 1):
                outcomes.add(winner == favorite)
            elif record.get("result_marker") == "✅ PRONOSTICO CONFERMATO":
                outcomes.add(False)
            elif record.get("result_marker") == "❌ PRONOSTICO NON CONFERMATO":
                outcomes.add(True)
        if outcomes == {True}:
            wins += 1
        elif outcomes == {False}:
            losses += 1
        elif not outcomes and all(not r.get("finalized") for r in records):
            pending += 1
        elif not outcomes and all(r.get("neutral_reason") == "retired" for r in records):
            neutral += 1
        else:
            unknown += 1
    total = wins + losses
    return dict(matches=len(groups), wins=wins, losses=losses, pending=pending,
                unknown=unknown, neutral=neutral, win_pct=round(100 * wins / total, 2) if total else None)


def print_favorite_statistics(state):
    stats = favorite_statistics(state)
    # Keep the public aggregate compatible with the workflow allowlist.
    # Neutral matches remain counted in matches and are derivable by subtraction.
    print("Statistiche favoriti tennis:", " ".join(f"{k}={stats[k]}" for k in ("matches", "wins", "losses", "pending", "unknown", "win_pct")))

    records = [r for r in state.get("telegram_alerts", {}).values() if r.get("alert_type") == "break_recovery"]
    totals = {k: sum(r.get("break_outcome", "pending") == k for r in records)
              for k in ("success", "failure", "unknown", "pending", "neutral")}
    verified = totals["success"] + totals["failure"]
    print("Statistiche Break Recovery:", totals, "success_pct=", round(100*totals["success"]/verified,2) if verified else None)
