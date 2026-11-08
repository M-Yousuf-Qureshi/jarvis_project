"""
Proactive alerts and scheduled messages for JARVIS.

* Scheduled messages: "send WhatsApp to Ali at 5 pm saying happy birthday".
  Stored on disk (jarvis_scheduled.json), so they survive restarts.
* Proactive alerts: low battery, high memory, low disk space and (optional)
  new email. Switch them on and off by voice. Settings live in jarvis_settings.json.

Everything here runs in one background thread started from main.py.
This module never imports main.py, so there is no circular import.
"""

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta

import psutil

from modules import prayer
from modules.system_tasks import parse_reminder

_DATA_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCHEDULE_FILE = "jarvis_scheduled.json"
_SETTINGS_FILE = "jarvis_settings.json"
_lock = threading.RLock()

DEFAULT_SETTINGS = {"alerts_enabled": True, "email_alerts": False}

# A scheduled message that is this late (laptop asleep, JARVIS closed) is NOT sent
# automatically, because an old message sent at a strange time can be embarrassing.
MISSED_AFTER_MINUTES = 15

BATTERY_LEVELS = (20, 10, 5)
RAM_ALERT_PERCENT = 90
DISK_ALERT_GB = 10
EMAIL_CHECK_SECONDS = 300


# ---------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------

def _load(filename: str, default):
    with _lock:
        try:
            with open(os.path.join(_DATA_DIR, filename), encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default


def _save(filename: str, data) -> None:
    with _lock:
        try:
            with open(os.path.join(_DATA_DIR, filename), "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"[Proactive Warning]: Could not save {filename}: {e}")


def get_settings() -> dict:
    settings = dict(DEFAULT_SETTINGS)
    saved = _load(_SETTINGS_FILE, {})
    if isinstance(saved, dict):
        settings.update({k: v for k, v in saved.items() if k in DEFAULT_SETTINGS})
    return settings


def set_setting(key: str, value) -> None:
    settings = get_settings()
    settings[key] = value
    _save(_SETTINGS_FILE, settings)


# ---------------------------------------------------------------------
# Scheduled messages: storage
# ---------------------------------------------------------------------

def describe_due(due: datetime) -> str:
    """'5:00 PM today' / '9:00 AM tomorrow' / '6:30 PM on Monday 12 October'."""
    today = datetime.now().date()
    clock = due.strftime("%I:%M %p").lstrip("0")
    if due.date() == today:
        return f"{clock} today"
    if due.date() == today + timedelta(days=1):
        return f"{clock} tomorrow"
    return f"{clock} on {due.strftime('%A %d %B')}"


def add_scheduled(channel: str, recipient: str, body: str, due: datetime) -> int:
    with _lock:
        items = _load(_SCHEDULE_FILE, [])
        new_id = max([i.get("id", 0) for i in items] + [0]) + 1
        items.append({
            "id": new_id,
            "channel": channel,
            "recipient": recipient,
            "body": body,
            "due": due.isoformat(timespec="seconds"),
        })
        _save(_SCHEDULE_FILE, items)
        return new_id


def list_scheduled() -> list[dict]:
    items = []
    for item in _load(_SCHEDULE_FILE, []):
        try:
            item = dict(item)
            item["due_dt"] = datetime.fromisoformat(item["due"])
            items.append(item)
        except Exception:
            continue
    return sorted(items, key=lambda i: i["due_dt"])


def cancel_all_scheduled() -> int:
    with _lock:
        count = len(_load(_SCHEDULE_FILE, []))
        _save(_SCHEDULE_FILE, [])
        return count


def _pop_due(now: datetime | None = None) -> tuple[list[dict], list[dict]]:
    """Removes and returns (due_now, missed). Missed = more than MISSED_AFTER_MINUTES late."""
    now = now or datetime.now()
    with _lock:
        items = _load(_SCHEDULE_FILE, [])
        keep, due_now, missed = [], [], []
        for item in items:
            try:
                due = datetime.fromisoformat(item["due"])
            except Exception:
                continue  # corrupt entry: drop it
            if due > now:
                keep.append(item)
            elif now - due > timedelta(minutes=MISSED_AFTER_MINUTES):
                missed.append(item)
            else:
                due_now.append(item)
        if len(keep) != len(items):
            _save(_SCHEDULE_FILE, keep)
        return due_now, missed


# ---------------------------------------------------------------------
# Scheduled messages: understanding the spoken command
# ---------------------------------------------------------------------

_SAYING_RE = re.compile(
    r"\b(?:that says|and say|and tell (?:him|her|them)|with the message|with message|saying|says|say)\b\s*(.*)$"
)
_CHANNEL_WORD_RE = re.compile(r"\b(whats ?app|e-?mail|mail|message|text)\b")
_RECIPIENT_STOP = (
    r"(?=\s+(?:at|in|by|on|tomorrow|tonight|today|saying|say|says|that|about|with|through|via|using)\b|$)"
)


def is_schedule_command(query_lower: str) -> bool:
    """
    True for: 'schedule a whatsapp message', 'send whatsapp to ali at 5 pm saying hi',
    'email zeeshan in 10 minutes saying the meeting moved'.
    The time must come BEFORE 'saying'. A time inside the message text is ignored.
    """
    q = query_lower
    if re.search(r"\bremind me\b|\balarm\b", q) or not _CHANNEL_WORD_RE.search(q):
        return False
    if re.search(r"\b(list|show|what|any|cancel|clear|delete|remove)\b", q):
        return False
    if re.search(r"\bschedule\b", q):
        return True
    m = _SAYING_RE.search(q)
    return bool(m and parse_reminder(q[: m.start()]) is not None)


def parse_scheduled_message(query: str) -> dict:
    """
    Pulls what it can out of the sentence. Missing parts come back as None
    and main.py asks for them by voice.
    Returns {'channel', 'recipient', 'body', 'due'}.
    """
    q = query.strip()
    ql = q.lower()
    info = {"channel": None, "recipient": None, "body": None, "due": None}

    m = _SAYING_RE.search(ql)
    head = ql
    if m:
        source = q if len(q) == len(ql) else ql
        info["body"] = source[m.start(1):].strip() or None
        head = ql[: m.start()].strip()

    if re.search(r"\bwhats ?app\b", head):
        info["channel"] = "whatsapp"
    elif re.search(r"\be-?mail\b|\bmail\b", head):
        info["channel"] = "email"

    parsed = parse_reminder(head)
    if parsed:
        info["due"] = parsed[0]

    rm = re.search(r"\bto\s+(.+?)" + _RECIPIENT_STOP, head)
    if not rm:
        rm = re.search(
            r"\b(?:email|mail|whatsapp|message|text)\s+(?!to\b|a\b|an\b|message\b|whatsapp\b|email\b)(.+?)"
            + _RECIPIENT_STOP,
            head,
        )
    if rm:
        name = rm.group(1).strip()
        name = re.sub(r"\b(a|an|the)?\s*(whats ?app|e-?mail|mail|message|text)\b", " ", name)
        name = re.sub(r"\s+", " ", name).strip()
        if name in {"me", "my self", "mine", "my"}:
            name = "myself"
        info["recipient"] = name or None
    return info


# ---------------------------------------------------------------------
# Voice commands for settings and for listing/cancelling
# ---------------------------------------------------------------------

_ALERT_WORD_RE = re.compile(r"\balerts?\b")
_SCHEDULED_WORD_RE = re.compile(r"\bscheduled\s+(?:messages?|emails?|whatsapps?|texts?)\b")


def is_proactive_command(query_lower: str) -> bool:
    return bool(_ALERT_WORD_RE.search(query_lower) or _SCHEDULED_WORD_RE.search(query_lower))


def process_proactive_command(query_lower: str) -> str | None:
    q = query_lower

    if _SCHEDULED_WORD_RE.search(q):
        if re.search(r"\b(cancel|clear|delete|remove)\b", q):
            count = cancel_all_scheduled()
            if not count:
                return "You have no scheduled messages."
            plural = "" if count == 1 else "s"
            return f"Cancelled {count} scheduled message{plural}."
        items = list_scheduled()
        if not items:
            return "You have no scheduled messages."
        parts = []
        for i in items[:5]:
            channel_name = "WhatsApp" if i["channel"] == "whatsapp" else "email"
            parts.append(f"{channel_name} to {i['recipient']} at {describe_due(i['due_dt'])}")
        word = "message" if len(items) == 1 else "messages"
        return f"You have {len(items)} scheduled {word}: " + "; ".join(parts) + "."

    if _ALERT_WORD_RE.search(q):
        is_email = bool(re.search(r"\be-?mail\b|\bmail\b|\binbox\b", q))
        key = "email_alerts" if is_email else "alerts_enabled"
        label = "Email alerts" if is_email else "Alerts"
        if re.search(r"\b(turn on|enable|start|activate|switch on)\b", q):
            set_setting(key, True)
            if is_email:
                return "Email alerts are on. I will tell you when new mail arrives."
            return "Alerts are on. I will warn you about low battery, high memory and low disk space."
        if re.search(r"\b(turn off|disable|stop|mute|deactivate|switch off)\b", q):
            set_setting(key, False)
            return f"{label} are off."
        s = get_settings()
        a = "on" if s["alerts_enabled"] else "off"
        e = "on" if s["email_alerts"] else "off"
        return f"System alerts are {a}. Email alerts are {e}."
    return None


# ---------------------------------------------------------------------
# Background watcher
# ---------------------------------------------------------------------

_started = False


def _say(speak_fn, text: str) -> None:
    for _ in range(3):  # retry if the voice engine is busy
        try:
            speak_fn(text)
            return
        except Exception as e:
            print(f"[Proactive Speak Warning]: {e}")
            time.sleep(3)


def new_alert_state() -> dict:
    return {"battery_sent": set(), "ram_hits": 0, "ram_last": 0.0, "disk_last": 0.0,
            "email_base": None, "email_last": 0.0}


def check_alerts(state: dict, speak_fn, read_unread=None, now: float | None = None) -> None:
    """One pass over all proactive alerts. Called about once a minute."""
    # prayer alerts have their own on/off switch ("turn on prayer alerts")
    try:
        for prayer_name in prayer.pop_due(state):
            _say(speak_fn, f"Sir, it is time for {prayer_name} prayer.")
    except Exception as e:
        print(f"[Proactive Warning]: Prayer alert failed: {e}")

    settings = get_settings()
    if not settings["alerts_enabled"]:
        return
    now = time.time() if now is None else now

    # --- battery: warn at 20%, 10% and 5% (once each per discharge) ---
    try:
        battery = psutil.sensors_battery()
    except Exception:
        battery = None
    if battery:
        if battery.power_plugged:
            state["battery_sent"].clear()
        else:
            candidates = [lvl for lvl in BATTERY_LEVELS if battery.percent <= lvl]
            if candidates:
                level = min(candidates)
                if level not in state["battery_sent"]:
                    state["battery_sent"].update(l for l in BATTERY_LEVELS if l >= level)
                    _say(speak_fn, f"Sir, your battery is at {int(battery.percent)} percent. Please plug in the charger.")

    # --- memory: 90% or more two checks in a row, then quiet for 30 minutes ---
    try:
        ram = psutil.virtual_memory().percent
        if ram >= RAM_ALERT_PERCENT:
            state["ram_hits"] += 1
            if state["ram_hits"] >= 2 and now - state["ram_last"] > 1800:
                state["ram_last"] = now
                _say(speak_fn, f"Sir, memory usage is at {int(ram)} percent. Closing a few apps may help.")
        else:
            state["ram_hits"] = 0
    except Exception as e:
        print(f"[Proactive Warning]: Memory check failed: {e}")

    # --- disk: under 10 GB free on C:, at most every 6 hours ---
    try:
        free_gb = psutil.disk_usage("C:\\").free / (1024 ** 3)
        if free_gb < DISK_ALERT_GB and now - state["disk_last"] > 6 * 3600:
            state["disk_last"] = now
            _say(speak_fn, f"Sir, drive C has only {free_gb:.1f} gigabytes free. You may want to clean up.")
    except Exception:
        pass

    # --- new email (off by default; say "turn on email alerts") ---
    if settings["email_alerts"] and read_unread and now - state["email_last"] >= EMAIL_CHECK_SECONDS:
        state["email_last"] = now
        try:
            text = str(read_unread())
            match = re.search(r"(\d[\d,]*)\s+unread", text)
            count = int(match.group(1).replace(",", "")) if match else (0 if "no unread" in text.lower() else None)
            if count is not None:
                base = state["email_base"]
                state["email_base"] = count
                if base is not None and count > base:
                    new_count = count - base
                    plural = "" if new_count == 1 else "s"
                    _say(speak_fn, f"Sir, you have {new_count} new email{plural}. Say check email to hear them.")
        except Exception as e:
            print(f"[Proactive Warning]: Email check failed: {e}")


def deliver_scheduled(entry: dict, speak_fn, send_whatsapp=None, send_email=None) -> None:
    """Sends one scheduled message and tells the user what happened."""
    channel, recipient, body = entry["channel"], entry["recipient"], entry["body"]
    try:
        if channel == "email":
            if not send_email:
                raise RuntimeError("email sender not available")
            result = send_email(recipient, "Message from JARVIS", body)
            _say(speak_fn, f"Scheduled email to {recipient}. {result}")
        else:
            if not send_whatsapp:
                raise RuntimeError("WhatsApp sender not available")
            _say(
                speak_fn,
                f"Sir, it is time to send your scheduled WhatsApp message to {recipient}. "
                "Please do not touch the keyboard or mouse for thirty seconds.",
            )
            time.sleep(5)
            if send_whatsapp(recipient, body):
                _say(speak_fn, f"Scheduled WhatsApp message sent to {recipient}.")
            else:
                _say(speak_fn, f"I could not send the scheduled WhatsApp message to {recipient}. Please check WhatsApp Web.")
    except Exception as e:
        print(f"[Proactive Error]: Scheduled message failed: {e}")
        _say(speak_fn, f"I could not send the scheduled message to {recipient}.")


def process_due_messages(speak_fn, send_whatsapp=None, send_email=None, now: datetime | None = None) -> None:
    due_now, missed = _pop_due(now)
    for entry in missed:
        print(f"[Proactive]: Missed scheduled message to {entry['recipient']}")
        _say(
            speak_fn,
            f"Sir, I missed your scheduled {entry['channel']} message to {entry['recipient']} "
            "because I was not running at that time. I did not send it.",
        )
    for entry in due_now:
        print(f"[Proactive]: Sending scheduled {entry['channel']} message to {entry['recipient']}")
        deliver_scheduled(entry, speak_fn, send_whatsapp, send_email)


def start_proactive_watcher(speak_fn, log_fn=None, send_whatsapp=None, send_email=None, read_unread=None) -> None:
    """Starts the background thread (once). Safe to call from main.py and gui.py."""
    global _started
    if _started:
        return
    _started = True
    state = new_alert_state()

    def _loop() -> None:
        time.sleep(12)  # let the greeting finish first
        last_alert_check = 0.0
        while True:
            try:
                process_due_messages(speak_fn, send_whatsapp, send_email)
            except Exception as e:
                print(f"[Proactive Error]: {e}")
            if time.time() - last_alert_check >= 60:
                last_alert_check = time.time()
                try:
                    check_alerts(state, speak_fn, read_unread)
                except Exception as e:
                    print(f"[Proactive Error]: {e}")
            time.sleep(5)

    threading.Thread(target=_loop, daemon=True, name="proactive-watcher").start()
    