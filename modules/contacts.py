"""
Contacts you add by voice.  Saved in contacts.json next to the program and
merged into config.CONTACTS, so email and WhatsApp find them automatically.
Contacts written in config.py can be read but never changed or removed by voice.
"""

import json
import re
import threading

import config

_lock = threading.RLock()
RESERVED = {"me", "myself", "my self"}

DIGIT_WORDS = {
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}
_EMAIL_RE = re.compile(r"^[\w.+-]+@[\w-]+(?:\.[\w-]+)+$")


# ---------------------------------------------------------------------
# Understanding what was said
# ---------------------------------------------------------------------

def spoken_to_digits(text: str) -> str:
    """'zero three double zero 1234567' / '0300 1234567' -> '03001234567' (keeps a leading +)."""
    out, repeat = [], 1
    for token in re.findall(r"[a-z]+|\+|\d+", (text or "").lower()):
        if token == "double":
            repeat = 2
            continue
        if token == "triple":
            repeat = 3
            continue
        if token in DIGIT_WORDS:
            out.append(DIGIT_WORDS[token] * repeat)
        elif token == "plus" or token == "+":
            out.append("+")
        elif token.isdigit():
            out.append(token * repeat)
        repeat = 1
    joined = "".join(out)
    return ("+" if joined.startswith("+") else "") + joined.replace("+", "")


def normalize_phone(raw) -> str | None:
    """03001234567 / 3001234567 / 923001234567 / +923001234567 -> +923001234567. None if it is not a phone number."""
    s = re.sub(r"[^\d+]", "", str(raw or ""))
    if not s:
        return None
    if s.startswith("00"):
        s = "+" + s[2:]
    elif s.startswith("0") and len(s) == 11:
        s = "+92" + s[1:]
    elif not s.startswith("+") and len(s) == 10 and s.startswith("3"):
        s = "+92" + s
    elif not s.startswith("+"):
        s = "+" + s
    digits = s.lstrip("+")
    if not digits.isdigit() or not (10 <= len(digits) <= 15):
        return None
    return "+" + digits


def spoken_to_email(text: str) -> str | None:
    """'zohaib at gmail dot com' -> 'zohaib@gmail.com'. None if it does not look like an address."""
    t = (text or "").lower().strip()
    t = re.sub(r"\b(?:at the rate(?: of)?|at)\b", "@", t)
    t = re.sub(r"\bdot\b", ".", t)
    t = re.sub(r"\bunderscore\b", "_", t)
    t = re.sub(r"\b(?:dash|hyphen)\b", "-", t)
    t = re.sub(r"\s+", "", t)
    return t if _EMAIL_RE.match(t) else None


def clean_name(text: str) -> str:
    """'a new contact called Zohaib' -> 'zohaib'. Empty string if it is not a usable name."""
    t = re.sub(r"[^a-z ]", " ", (text or "").lower())
    t = re.sub(r"\b(?:please|jarvis|new|named|called|name|contact|a|an|the|for|as)\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t if 2 <= len(t) <= 30 else ""


# ---------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------

def _read() -> dict:
    try:
        with open(config.CONTACTS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        print(f"[Contacts Warning]: Could not read contacts.json: {e}")
        return {}


def _write(data: dict) -> None:
    with open(config.CONTACTS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def is_builtin(name: str) -> bool:
    """True for names written in config.py (and 'me' / 'myself'): these cannot be changed by voice."""
    return name in getattr(config, "BUILTIN_CONTACTS", set()) or name in RESERVED


def add_contact(name: str, phone: str, email: str | None = None) -> None:
    entry = {"phone": phone}
    if email:
        entry["email"] = email  # never store an empty email: sending to "" would fall back to your own address
    with _lock:
        data = _read()
        data[name] = entry
        _write(data)
    config.CONTACTS[name] = entry


def remove_contact(name: str) -> str:
    """Returns 'removed', 'builtin' or 'missing'."""
    if is_builtin(name):
        return "builtin"
    with _lock:
        data = _read()
        if name not in data:
            return "missing"
        del data[name]
        _write(data)
    config.CONTACTS.pop(name, None)
    return "removed"


def all_names() -> list[str]:
    return sorted(n for n in config.CONTACTS if n not in RESERVED)
