"""
Prayer times (free Aladhan API) and optional spoken prayer alerts.

Settings and a small cache live in jarvis_prayer.json next to the program.
Alerts are OFF until you say "turn on prayer alerts".
Defaults can be changed in config.py: PRAYER_CITY, PRAYER_COUNTRY, PRAYER_METHOD, PRAYER_SCHOOL.
This module never imports proactive.py or main.py, so there is no circular import.
"""

import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta

import requests

import config

_DATA_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FILE = os.path.join(_DATA_DIR, "jarvis_prayer.json")
_lock = threading.RLock()

PRAYERS = ["Fajr", "Dhuhr", "Asr", "Maghrib", "Isha"]
SPOKEN = {"Fajr": "Fajr", "Dhuhr": "Zuhr", "Asr": "Asr", "Maghrib": "Maghrib", "Isha": "Isha"}
ALERT_WINDOW_MINUTES = 5   # an alert still fires if JARVIS notices the time up to 5 minutes late

_ALIASES = {
    "fajr": "Fajr", "fajar": "Fajr", "fajer": "Fajr",
    "zuhr": "Dhuhr", "dhuhr": "Dhuhr", "duhr": "Dhuhr", "zohar": "Dhuhr", "johar": "Dhuhr", "zuhar": "Dhuhr",
    "asr": "Asr", "asar": "Asr",
    "maghrib": "Maghrib", "magrib": "Maghrib", "maghreb": "Maghrib",
    "isha": "Isha", "esha": "Isha",
}
_PRAYER_WORD = r"(?:prayers?|namaz|salah|salat|azan|adhan)"
_NAMES = "|".join(sorted(_ALIASES, key=len, reverse=True))
_CMD_RES = [
    re.compile(rf"\b{_PRAYER_WORD}\s+(?:times?|timings?|schedule)\b"),
    re.compile(rf"\b(?:times?|timings?)\s+(?:of|for)\s+(?:the\s+)?(?:{_PRAYER_WORD}|{_NAMES})\b"),
    re.compile(rf"\b(?:next|upcoming)\s+{_PRAYER_WORD}\b"),
    re.compile(rf"\bwhen\s+is\s+(?:the\s+)?(?:next\s+)?(?:{_PRAYER_WORD}|{_NAMES})\b"),
    re.compile(rf"\b(?:{_NAMES})\s+(?:time|timing|prayer|namaz)\b"),
    re.compile(rf"\b{_PRAYER_WORD}\s+(?:alerts?|reminders?|notifications?)\b"),
    re.compile(rf"\b(?:set|change)\s+(?:the\s+)?{_PRAYER_WORD}\s+(?:city|location)\b"),
]
_TIME_RE = re.compile(r"(\d{1,2}):(\d{2})")


# ---------------------------------------------------------------------
# Settings and cache
# ---------------------------------------------------------------------

def _load() -> dict:
    with _lock:
        try:
            with open(_FILE, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}


def _save(state: dict) -> None:
    with _lock:
        try:
            with open(_FILE, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"[Prayer Warning]: Could not save {_FILE}: {e}")


def get_settings() -> dict:
    state = _load()
    return {
        "enabled": bool(state.get("enabled", False)),
        "city": str(state.get("city") or getattr(config, "PRAYER_CITY", "Islamabad")),
        "country": str(state.get("country") or getattr(config, "PRAYER_COUNTRY", "Pakistan")),
    }


def set_settings(**changes) -> None:
    with _lock:
        state = _load()
        state.update(changes)
        _save(state)


# ---------------------------------------------------------------------
# Fetching times
# ---------------------------------------------------------------------

def _fetch(day: date, city: str, country: str) -> dict | None:
    """Raw {'Fajr': '05:01', ...} for one day from the Aladhan API, or None on any problem."""
    url = f"https://api.aladhan.com/v1/timingsByCity/{day.strftime('%d-%m-%Y')}"
    params = {
        "city": city,
        "country": country,
        "method": getattr(config, "PRAYER_METHOD", 1),   # 1 = University of Islamic Sciences, Karachi
        "school": getattr(config, "PRAYER_SCHOOL", 1),   # 1 = Hanafi Asr (0 = Shafi)
    }
    try:
        response = requests.get(url, params=params, timeout=8)
        if response.status_code != 200:
            print(f"[Prayer Warning]: API answered {response.status_code} for {city}, {country}.")
            return None
        timings = response.json()["data"]["timings"]
        raw = {}
        for name in PRAYERS:
            match = _TIME_RE.search(str(timings.get(name, "")))
            if not match:
                return None
            raw[name] = f"{int(match.group(1)):02d}:{match.group(2)}"
        return raw
    except Exception as e:
        print(f"[Prayer Warning]: Could not fetch prayer times: {e}")
        return None


def _to_datetimes(day: date, raw: dict) -> dict:
    out = {}
    for name, clock in raw.items():
        hour, minute = clock.split(":")
        out[name] = datetime(day.year, day.month, day.day, int(hour), int(minute))
    return out


def get_timings(day: date | None = None) -> dict | None:
    """{'Fajr': datetime, ...} for the day (cached on disk, so it asks the internet once a day)."""
    day = day or date.today()
    settings = get_settings()
    key = f"{day.isoformat()}|{settings['city'].lower()}|{settings['country'].lower()}"

    cache = _load().get("cache", {})
    if key in cache:
        return _to_datetimes(day, cache[key])

    raw = _fetch(day, settings["city"], settings["country"])
    if raw is None:
        return None
    with _lock:
        state = _load()
        today = date.today().isoformat()
        cache = {k: v for k, v in state.get("cache", {}).items() if k.split("|")[0] >= today}
        cache[key] = raw
        state["cache"] = cache
        _save(state)
    return _to_datetimes(day, raw)


def next_prayer(now: datetime | None = None) -> tuple[str, datetime] | None:
    now = now or datetime.now()
    today = get_timings(now.date())
    if today:
        for name in PRAYERS:
            if today[name] > now:
                return name, today[name]
    tomorrow = get_timings(now.date() + timedelta(days=1))
    if tomorrow:
        return "Fajr", tomorrow["Fajr"]
    return None


# ---------------------------------------------------------------------
# Spoken answers
# ---------------------------------------------------------------------

def _clock(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0")


def _span(delta: timedelta) -> str:
    minutes = max(int(delta.total_seconds() // 60), 0)
    hours, minutes = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes or not hours:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    return " ".join(parts)


_OFFLINE = "I couldn't fetch prayer times. Please check your internet connection and the prayer city."


def next_prayer_text(now: datetime | None = None) -> str:
    now = now or datetime.now()
    found = next_prayer(now)
    if not found:
        return _OFFLINE
    name, when = found
    return f"The next prayer is {SPOKEN[name]} at {_clock(when)}, in {_span(when - now)}."


def all_times_text() -> str:
    timings = get_timings()
    if not timings:
        return _OFFLINE
    city = get_settings()["city"]
    parts = ", ".join(f"{SPOKEN[n]} at {_clock(timings[n])}" for n in PRAYERS)
    return f"Prayer times for {city} today: {parts}."


def _find_prayer_name(q: str) -> str | None:
    for word in re.findall(r"[a-z']+", q):
        if word in _ALIASES:
            return _ALIASES[word]
    return None


# ---------------------------------------------------------------------
# Voice commands
# ---------------------------------------------------------------------

def is_prayer_command(query_lower: str) -> bool:
    q = query_lower or ""
    if re.search(r"\bremind me\b", q):
        return False
    return bool(re.fullmatch(rf"(?:{_NAMES})[\s?!.]*", q.strip())) or any(rx.search(q) for rx in _CMD_RES)


def process_prayer_command(query_lower: str) -> str | None:
    q = (query_lower or "").lower().strip()
    settings = get_settings()

    # "set prayer city to Karachi"  /  "change prayer city to Dubai in UAE"
    m = re.search(
        rf"\b(?:set|change)\s+(?:the\s+)?{_PRAYER_WORD}\s+(?:city|location)\s+(?:to|as)\s+([a-z ]+?)(?:\s+in\s+([a-z ]+))?\s*$",
        q,
    )
    if m:
        city = m.group(1).strip().title()
        country = (m.group(2) or settings["country"]).strip().title()
        set_settings(city=city, country=country)
        if get_timings() is None:
            set_settings(city=settings["city"], country=settings["country"])
            return f"I couldn't find prayer times for {city}, so I kept {settings['city']}."
        return f"Prayer city set to {city}. {next_prayer_text()}"

    # alerts on / off / status
    if re.search(rf"\b{_PRAYER_WORD}\s+(?:alerts?|reminders?|notifications?)\b", q):
        if re.search(r"\b(?:turn on|enable|start|activate|switch on)\b", q):
            if get_timings() is None:
                return f"I couldn't fetch prayer times for {settings['city']}, so alerts stay off. {_OFFLINE}"
            set_settings(enabled=True)
            return (f"Prayer alerts are on for {settings['city']}. I will tell you when each prayer time starts. "
                    "Keep JARVIS running.")
        if re.search(r"\b(?:turn off|disable|stop|mute|deactivate|switch off)\b", q):
            set_settings(enabled=False)
            return "Prayer alerts are off."
        state = "on" if settings["enabled"] else "off"
        return f"Prayer alerts are {state} for {settings['city']}."

    # one specific prayer
    name = _find_prayer_name(q)
    if name:
        timings = get_timings()
        if not timings:
            return _OFFLINE
        when = timings[name]
        tense = "is" if when > datetime.now() else "was"
        return f"{SPOKEN[name]} {tense} at {_clock(when)} today."

    if re.search(r"\b(?:next|upcoming)\b", q):
        return next_prayer_text()
    return all_times_text()


# ---------------------------------------------------------------------
# Alerts (called about once a minute from proactive.py)
# ---------------------------------------------------------------------

def pop_due(state: dict, now: datetime | None = None, force: bool = False) -> list[str]:
    """Spoken names of prayers whose time has just started and were not announced yet today."""
    if not force and not get_settings()["enabled"]:
        return []
    if time.time() < state.get("prayer_retry_at", 0.0):
        return []

    now = now or datetime.now()
    timings = get_timings(now.date())
    if timings is None:
        state["prayer_retry_at"] = time.time() + 600   # no internet: try again in 10 minutes
        return []

    today = str(now.date())
    fired = {k for k in state.setdefault("prayer_fired", set()) if k.startswith(today)}
    state["prayer_fired"] = fired

    due = []
    for name in PRAYERS:
        key = f"{today}-{name}"
        late = now - timings[name]
        if key not in fired and timedelta(0) <= late <= timedelta(minutes=ALERT_WINDOW_MINUTES):
            fired.add(key)
            due.append(SPOKEN[name])
    return due
