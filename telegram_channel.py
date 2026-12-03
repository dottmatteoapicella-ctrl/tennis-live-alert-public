"""Publish a second copy of an alert and keep its final result in sync."""

import os
from datetime import datetime, timezone

import requests


def channel_for(primary_chat_id):
    channel = os.environ.get("TELEGRAM_CHANNEL_ID", "").strip()
    return channel if channel and channel != str(primary_chat_id).strip() else None


def publish(record, primary_chat_id, send):
    channel = channel_for(primary_chat_id)
    if not channel or record.get("channel_message_id"):
        return False
    try:
        message_id = send(channel, record["text"])
    except (requests.RequestException, RuntimeError, ValueError):
        print("Invio canale Telegram fallito")
        return False
    if type(message_id) is not int or message_id <= 0:
        print("Invio canale Telegram fallito")
        return False
    record.update(channel_chat_id=channel, channel_message_id=message_id,
                  channel_sent_at=datetime.now(timezone.utc).isoformat())
    print("Invio canale Telegram confermato")
    return True


def queue_final(record, body):
    if record.get("channel_message_id") and record.get("channel_chat_id"):
        record["channel_final_text"] = body


def sync_finals(state, token, primary_chat_id):
    channel = channel_for(primary_chat_id)
    if not channel:
        return
    due = [
        row for row in state.get("telegram_alerts", {}).values()
        if row.get("channel_chat_id") == channel and row.get("channel_final_text")
    ]
    for row in sorted(due, key=lambda record: record.get("channel_edit_attempts", 0))[:3]:
        row["channel_edit_attempts"] = row.get("channel_edit_attempts", 0) + 1
        try:
            response = requests.post(
                f"https://api.telegram.org/bot{token}/editMessageText",
                data={"chat_id": channel, "message_id": row["channel_message_id"], "text": row["channel_final_text"]},
                timeout=6,
                allow_redirects=False,
            )
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError("Invalid Telegram response")
            description = str(result.get("description", "")).lower()
            unchanged = response.status_code == 400 and "message is not modified" in description
            if not unchanged:
                response.raise_for_status()
                if not result.get("ok"):
                    raise ValueError("Telegram edit not confirmed")
        except (requests.RequestException, ValueError):
            print("Aggiornamento esito nel canale Telegram da ritentare")
            continue
        row.pop("channel_final_text")
        row.pop("channel_edit_attempts")
        print("Aggiornamento esito nel canale Telegram confermato")
