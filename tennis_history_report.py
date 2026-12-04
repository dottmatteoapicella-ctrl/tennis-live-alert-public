"""Read-only aggregate report; no network calls."""
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
from tennis_telegram_outcomes import favorite_statistics
from tennis_t2_lay import report as t2_lay_report
from tennis_t4 import STRATEGY as T4

def prematch_prices(r):
    body = r.get("text", "")
    if "💰 QUOTE PRE-MATCH\n" not in body:
        return None
    lines = body.split("💰 QUOTE PRE-MATCH\n", 1)[1].splitlines()[:2]
    players = r.get("players", [])
    if len(lines) != 2 or len(players) != 2:
        return None
    values = []
    for line, player in zip(lines, players):
        m = re.fullmatch(re.escape(player) + r": (\d+\.\d+)", line)
        if not m:
            return None
        values.append(m.group(1))
    return values


def odds(r):
    if r.get("alert_type") == "break_recovery":
        m = re.search(r"Quota pre-match: (\d+\.\d+)\s*$", r.get("text", ""), re.M)
        return float(m.group(1)) if m else None
    prices = prematch_prices(r)
    if prices is None:
        return None
    values = list(map(float, prices))
    return min(values) if min(values) >= 1 and values[0] != values[1] else None

def outcome(r):
    if not r.get("finalized"):
        return "pending"
    if r.get("neutral_reason") in ("retired", "t4_void"):
        return "neutral"
    if r.get("alert_type") in {"break_recovery", "underdog_break_recovery"}:
        v = r.get("break_outcome")
        return v if v in ("success", "failure", "neutral") else "unknown"
    return {"✅ PRONOSTICO CONFERMATO":"success", "❌ PRONOSTICO NON CONFERMATO":"failure"}.get(r.get("result_marker"), "unknown")

def summary(rows):
    counts = {k: sum(outcome(r) == k for r in rows) for k in ("success","failure","pending","neutral","unknown")}
    n = counts["success"] + counts["failure"]
    return dict(alerts=len(rows), **counts, success_pct=round(100*counts["success"]/n,2) if n else None)

def favorite_comeback_report(rows):
    groups = {}
    seen = set()
    for r in rows:
        if r.get("alert_type") != "favorito_primo_set":
            continue
        mid = r.get("match_id")
        fav = r.get("favorite_idx")
        if not mid or mid in seen or fav not in (0,1) or r.get("first_set_winner_idx") != 1-fav:
            continue
        seen.add(mid)
        tour = str(r.get("tour") or "").lower()
        if tour not in ("atp","challenger","wta"):
            tour = "unknown"
        surface = str(r.get("surface") or "unknown").lower()
        q = odds(r)
        band = "unknown" if q is None else str(next((b for b in (1.2,1.4,1.6,1.8,2.0) if q<=b), "2.0+"))
        gap = (r.get("ranking") or {}).get("gap")
        rank = "unknown" if type(gap) is not int or gap<0 else str(next((b for b in (10,25,50,100,200) if gap<=b),"200+"))
        winner = r.get("winner_idx")
        result = ("pending" if not r.get("finalized") else "neutral" if r.get("neutral_reason")=="retired" else "unknown" if winner not in (0,1) else "success" if winner==fav else "failure")
        for dimension, value in (("total","all"),("odds",band),("surface",surface),("ranking",rank)):
            key = (tour,dimension,value)
            counts = groups.setdefault(key,dict(success=0,failure=0,pending=0,neutral=0,unknown=0))
            counts[result] += 1
    for (tour,dimension,value), counts in sorted(groups.items()):
        n = counts["success"]+counts["failure"]
        print("TENNIS_FAVORITE_COMEBACK:",json.dumps(dict(tour=tour,dimension=dimension,band=value,alerts=sum(counts.values()),**counts,success_pct=round(100*counts["success"]/n,2) if n else None)))

def deciding_set_tour(record):
    tour = str(record.get("tour") or "").lower()
    if tour in {"atp", "wta", "challenger"}:
        return tour
    title = re.search(r"^🏆 (.+)$", record.get("text") or "", re.M)
    if title:
        if re.match(r"(?:ATP[ -]+)?Challenger\b", title[1], re.I):
            return "challenger"
        if re.match(r"WTA\b", title[1], re.I):
            return "wta"
        if re.match(r"ATP\b", title[1], re.I):
            return "atp"
    return "unknown"


def reconstructed_final_sets(record, tour):
    """Derive a 2–1 finish from a completed best-of-three match observed at 1–1."""
    tournament = re.search(r"^🏆 (.+)$", record.get("text") or "", re.M)
    atp_best_of_three = tournament and re.match(
        r"ATP (?:250|500|(?:Masters )?1000)\b", tournament[1], re.I,
    )
    if tour not in {"wta", "challenger"} and not (tour == "atp" and atp_best_of_three):
        return None
    winner = record.get("winner_idx")
    first = record.get("first_set_winner_idx")
    if type(winner) is not int or winner not in (0, 1) or type(first) is not int or first not in (0, 1):
        return None
    marker = "✅ PRONOSTICO CONFERMATO" if winner == first else "❌ PRONOSTICO NON CONFERMATO"
    if record.get("result_marker") != marker:
        return None
    score = re.search(r"^📊 (\d+-\d+) (\d+-\d+) (\d+-\d+)$", record.get("text") or "", re.M)
    if not score:
        return None
    sets = [tuple(map(int, part.split("-"))) for part in score.groups()]
    for home, away in sets[:2]:
        high, low = max(home, away), min(home, away)
        if not (high == 6 and low <= 4 or high == 7 and low in (5, 6)):
            return None
    if int(sets[0][0] < sets[0][1]) != first or int(sets[1][0] < sets[1][1]) == first or not any(sets[2]):
        return None
    return [2, 1] if winner == 0 else [1, 2]


def deciding_set_prices(record):
    prices = prematch_prices(record)
    if prices is not None:
        home, away = map(Decimal, prices)
        if min(home, away) > 1 and home != away:
            return home, away
    return None


def historical_deciding_set_ids(records):
    """Find older alerts that still need a provider result to enter the report."""
    return {
        str(record["match_id"])
        for record in records
        if record.get("alert_type") == "rimonta_terzo_set"
        and record.get("message_id") and record.get("finalized")
        and not record.get("neutral_reason") and record.get("final_sets") is None
        and str(record.get("match_id", "")).isdigit()
        and record.get("winner_idx") in (0, 1)
        and record.get("first_set_winner_idx") in (0, 1)
        and deciding_set_prices(record) is not None
        and reconstructed_final_sets(record, deciding_set_tour(record)) is None
    }


def deciding_set_report(rows):
    """Compare pre-match favorites in verified 2–1 finishes among T2 alerts."""
    excluded = Counter()
    groups = defaultdict(Counter)
    seen = set()
    reconstructed = 0
    for r in rows:
        if r.get("alert_type") != "rimonta_terzo_set":
            continue
        if not r.get("finalized") or r.get("neutral_reason"):
            excluded["unsettled_or_neutral"] += 1
            continue
        tour = deciding_set_tour(r)
        recorded = r.get("final_sets")
        sets = recorded if recorded is not None else reconstructed_final_sets(r, tour)
        if sets is None:
            excluded["missing_final_sets"] += 1
            continue
        if sets not in ([2, 1], [1, 2]):
            excluded["not_decided_in_third"] += 1
            continue
        winner = r.get("winner_idx")
        first = r.get("first_set_winner_idx")
        match_id = r.get("match_id")
        if not match_id or winner != sets.index(2) or first not in (0, 1):
            excluded["invalid_record"] += 1
            continue
        prices = deciding_set_prices(r)
        if prices is None:
            excluded["missing_favorite"] += 1
            continue
        home, away = prices
        match_id = str(match_id)
        if match_id in seen:
            continue
        seen.add(match_id)
        reconstructed += recorded is None

        favorite = int(home > away)
        path = "won_first_set" if first == favorite else "lost_first_set"
        quote = min(home, away)
        band = next((label for upper, label in DECIDING_SET_BANDS if quote <= upper), ">1.80")
        for path_group in ("all", path):
            for odds_group in ("all", band):
                groups[tour, path_group, odds_group][winner == favorite] += 1

    for (tour, path, band), counts in sorted(groups.items()):
        wins, losses = counts[True], counts[False]
        total = wins + losses
        print("TENNIS_FAVORITE_DECIDING_SET:", json.dumps(dict(
            tour=tour, path=path, odds_band=band, matches=total,
            favorite_wins=wins, favorite_losses=losses,
            favorite_loss_pct=round(100 * losses / total, 2),
            underdog_break_even=round(total / losses, 4) if losses else None,
        )))
    print("TENNIS_FAVORITE_DECIDING_SET_COVERAGE:", json.dumps(dict(
        included=len(seen), recorded=len(seen) - reconstructed,
        reconstructed=reconstructed, excluded=dict(excluded),
    )))


DECIDING_SET_BANDS = tuple(
    (Decimal(upper), upper) for upper in ("1.20", "1.40", "1.60", "1.80")
)


def report(state):
    rows = [r for r in state.get("telegram_alerts", {}).values()
            if r.get("message_id") and r.get("alert_type") != "underdog_break_recovery"]
    favorite_comeback_report(rows)
    deciding_set_report(rows)
    print("TENNIS_T2_LAY_SHADOW:", json.dumps(t2_lay_report(state), sort_keys=True))
    from tennis_t5 import quote_statistics, report as t5_report
    print('TENNIS_T5_SHADOW:', json.dumps(t5_report(state)))
    print("TENNIS_T1_LIVE_ODDS:", json.dumps(quote_statistics(
        [r for r in rows if r.get("alert_type") == "favorito_primo_set"]
    )))
    dates = []
    for r in rows:
        try:
            d = datetime.fromisoformat(r["created_at"])
            if d.tzinfo is not None:
                dates.append(d.astimezone(ZoneInfo("Europe/Rome")).date().isoformat())
        except (KeyError, ValueError, TypeError):
            pass
    print("TENNIS_HISTORY:", json.dumps(dict(first=min(dates,default=None),last=max(dates,default=None),dated=len(dates),**summary(rows))))
    print("TENNIS_FORM_ARCHIVE:", len(state.get("observed_form", {})))
    print("TENNIS_FAVORITES:", json.dumps(favorite_statistics(state)))
    for kind in ("favorito_primo_set","rimonta_terzo_set","break_recovery",T4):
        subset = [r for r in rows if r.get("alert_type") == kind]
        print("TENNIS_STRATEGY:", json.dumps(dict(strategy=kind,**summary(subset))))
        buckets = [[] for _ in range(7)]
        for r in subset:
            q = odds(r)
            i = 6 if q is None or q < 1 else next((i for i,b in enumerate((1.2,1.4,1.6,1.8,2.0)) if q <= b),5)
            buckets[i].append(r)
        for i,b in enumerate(buckets):
            print("TENNIS_ODDS:", json.dumps(dict(strategy=kind,band=i,**summary(b))))
        form_bands = [[] for _ in range(6)]
        for r in subset:
            form = r.get("form") or {}
            gap = form.get("gap")
            complete = len(form.get("players", [])) == 2 and all(p.get("sample")==10 for p in form["players"])
            i = 5 if not complete or gap is None else next((i for i,b in enumerate((10,20,40,60)) if gap<=b),4)
            form_bands[i].append(r)
        for i,b in enumerate(form_bands):
            print("TENNIS_FORM_REPORT:", json.dumps(dict(strategy=kind,band=i,**summary(b))))
        bands = [[] for _ in range(7)]
        for r in subset:
            gap = (r.get("ranking") or {}).get("gap")
            i = 6 if type(gap) is not int or gap < 0 else next((i for i,b in enumerate((10,25,50,100,200)) if gap <= b),5)
            bands[i].append(r)
        for i,b in enumerate(bands):
            print("TENNIS_RANKING_REPORT:", json.dumps(dict(strategy=kind,band=i,**summary(b))))

if __name__ == "__main__":
    path = Path("tennis_stato_nuovo.json")
    if path.exists():
        report(json.loads(path.read_text()))
    else:
        print("TENNIS_HISTORY: state unavailable")
