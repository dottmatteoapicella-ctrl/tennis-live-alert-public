"""Riepiloghi per il canale Telegram degli alert."""

import argparse
import http.client
import json
import os
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import subprocess
from tennis_history_report import outcome
from tennis_t4 import STRATEGY as T4
from tennis_t5 import quote_statistics

ROME = ZoneInfo("Europe/Rome")
SPORT = "tennis"
STRATEGIES = ["T1","T2","T3","T4"]
ALERTS_KEY = "telegram_alerts"


def load_report_state():
    process = subprocess.run(
        ["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", "200000",
         "-in", "tennis-state.enc", "-pass", "env:TELEGRAM_BOT_TOKEN"],
        capture_output=True, check=True,
    )
    return json.loads(process.stdout)


def classify(row):
    strategies = {"favorito_primo_set": "T1", "rimonta_terzo_set": "T2", "break_recovery": "T3", T4: "T4"}
    if row.get("alert_type") == "underdog_break_recovery":
        return "T3 sfavorita", outcome(row), False
    label = strategies.get(row.get("alert_type"), "Altri")
    return label, outcome(row), label == "T1" and row.get("t5_shadow") is True


def report_period(mode, today):
    if mode == "daily":
        return today - timedelta(days=1), today
    end = today.replace(day=1)
    return (end - timedelta(days=1)).replace(day=1), end


def summarize(state, channel, start, end, quote_rows=None):
    counts = {name: Counter() for name in STRATEGIES}
    undated = 0
    subset = Counter()
    for row in state.get(ALERTS_KEY, {}).values():
        if not isinstance(row, dict) or row.get("channel_chat_id") != channel:
            continue
        message_id = row.get("channel_message_id")
        if type(message_id) is not int or message_id <= 0:
            continue
        timestamp = row.get("channel_sent_at") or row.get("created_at")
        try:
            sent_at = datetime.fromisoformat(timestamp)
        except (ValueError, TypeError):
            sent_at = None
        if sent_at is None or sent_at.tzinfo is None:
            undated += 1
            continue
        day = sent_at.astimezone(ROME).date()
        if start <= day < end:
            strategy, result, in_t5 = classify(row)
            counts.setdefault(strategy, Counter())[result] += 1
            if strategy == "T1" and quote_rows is not None:
                quote_rows.append(row)
            if in_t5:
                subset[result] += 1
    return counts, subset, undated


def render_line(label, counts):
    if label == "T3 sfavorita":
        return f"{label} · Recuperi verificati: {counts['success']}"
    positive = counts["success"]
    negative = counts["failure"]
    verified = positive + negative
    rate = f"{100 * positive / verified:.1f}%".replace(".", ",") if verified else "—"
    return (
        f"{label} · {sum(counts.values())} alert · ✅ {positive} · ❌ {negative} · "
        f"⏳ {counts['pending']} · ⚪ {counts['unknown'] + counts['neutral']} · {rate}"
    )


def render(mode, start, end, counts, subset, undated, prices=None):
    title = "giornaliero" if mode == "daily" else "mensile"
    dates = start.strftime("%d/%m/%Y")
    if mode == "monthly":
        dates += " – " + (end - timedelta(days=1)).strftime("%d/%m/%Y")
    total = sum(sum(outcomes.values()) for outcomes in counts.values())
    lines = [f"Report {SPORT} {title}", dates, "", f"Alert nel canale: {total}"]
    lines.extend(render_line(name, outcomes) for name, outcomes in counts.items())
    if subset:
        lines.append(render_line("di cui T5", subset))
    for label, stats in (prices or {}).items():
        if stats["alerts"]:
            roi = stats["roi_pct"]
            detail = f"{roi:+.1f}% su {stats['priced_verified']} esiti".replace(".", ",") if roi is not None else "—"
            lines.append(f"{label} · quote live {stats['quoted']}/{stats['alerts']} · ROI simulato {detail}")
    lines.extend(["", "✅ Positivi · ❌ Negativi · ⏳ In attesa · ⚪ Neutri o non verificabili",
                  "Percentuale calcolata sui soli esiti positivi e negativi."])
    if undated:
        lines.append(f"Invii senza data valida nello storico: {undated}. Esclusi dal periodo.")
    return "\n".join(lines)


def send_report(token, channel, text):
    connection = http.client.HTTPSConnection("api.telegram.org", timeout=20)
    try:
        payload = json.dumps({"chat_id": channel, "text": text}).encode("utf-8")
        connection.request("POST", f"/bot{token}/sendMessage", body=payload,
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise SystemExit(f"Invio report Telegram fallito (HTTP {response.status}).")
        result = json.load(response)
    except (OSError, ValueError, http.client.HTTPException):
        raise SystemExit("Conferma di invio da Telegram non disponibile.") from None
    finally:
        connection.close()
    payload = result.get("result") if isinstance(result, dict) and result.get("ok") is True else None
    message_id = payload.get("message_id") if isinstance(payload, dict) else None
    if type(message_id) is not int or message_id <= 0:
        raise SystemExit("Telegram non ha confermato l'invio del report.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("daily", "monthly", "preview"))
    args = parser.parse_args()
    channel = os.environ.get("TELEGRAM_CHANNEL_ID", "").strip()
    if not channel or channel == os.environ.get("TELEGRAM_CHAT_ID", "").strip():
        raise SystemExit("Destinazione Telegram dedicata non configurata.")
    state = load_report_state()
    if not isinstance(state, dict) or not isinstance(state.get(ALERTS_KEY, {}), dict):
        raise SystemExit("Archivio alert non valido.")
    today = datetime.now(ROME).date()
    modes = ("daily", "monthly") if args.mode == "preview" else (args.mode,)
    for mode in modes:
        start, end = report_period(mode, today)
        quote_rows = []
        summary = summarize(state, channel, start, end, quote_rows)
        prices = {"T1": quote_statistics(quote_rows),
                  "T5": quote_statistics([r for r in quote_rows if r.get("t5_shadow") is True])}
        message = render(mode, start, end, *summary, prices=prices)
        if args.mode != "preview":
            send_report(os.environ["TELEGRAM_BOT_TOKEN"], channel, message)
            print("Telegram: invio del report confermato.")
    if args.mode == "preview":
        print("Archivio letto. Report giornaliero e mensile generati.")


if __name__ == "__main__":
    main()
