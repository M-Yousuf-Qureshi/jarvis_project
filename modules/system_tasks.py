import json
import os
import re
import subprocess
import time
import shutil
import tempfile
import platform
import difflib
import psutil
import pyautogui
import pygetwindow as gw
import requests
from datetime import datetime, timedelta


# =====================================================================
# LOCAL DOCUMENT SEARCH (NEW)
# =====================================================================

# File types JARVIS is allowed to find and send
DOCUMENT_EXTENSIONS = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".csv",
    ".ppt", ".pptx", ".txt", ".rtf", ".odt", ".md",
    ".jpg", ".jpeg", ".png", ".zip",
}

# Spoken type -> extensions (e.g. "resume pdf" or "report word file")
SPOKEN_FILE_TYPES = {
    "pdf": {".pdf"},
    "word": {".doc", ".docx"},
    "docx": {".docx"},
    "excel": {".xls", ".xlsx", ".csv"},
    "spreadsheet": {".xls", ".xlsx", ".csv"},
    "powerpoint": {".ppt", ".pptx"},
    "presentation": {".ppt", ".pptx"},
    "ppt": {".ppt", ".pptx"},
    "text": {".txt"},
    "image": {".jpg", ".jpeg", ".png"},
    "picture": {".jpg", ".jpeg", ".png"},
    "zip": {".zip"},
}

# Filler words removed from a spoken query before searching
_FILLER_WORDS = {
    "file", "files", "document", "documents", "doc", "the", "my", "a", "an",
    "named", "called", "of", "please", "send", "email", "find", "search", "for",
}

# Folders that are slow or useless to scan
_SKIP_DIRS = {
    "node_modules", ".git", "__pycache__", "venv", ".venv", "env",
    "site-packages", "appdata", ".cache", "$recycle.bin", ".idea", ".vscode",
}


def _normalize_name(text: str) -> str:
    """Lowercase and turn separators (_ - .) into spaces so 'Project_Proposal-v2' == 'project proposal v2'."""
    text = text.lower()
    text = re.sub(r"[_\-\.]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_spoken_file_query(spoken: str) -> tuple[str, set | None]:
    """
    Splits a spoken phrase into (keyword, allowed_extensions).
    'my resume pdf'          -> ('resume', {'.pdf'})
    'project proposal word'  -> ('project proposal', {'.doc', '.docx'})
    'invoice'                -> ('invoice', None)
    """
    words = spoken.lower().strip().split()
    extensions: set = set()
    keyword_words = []

    for word in words:
        if word in SPOKEN_FILE_TYPES:
            extensions |= SPOKEN_FILE_TYPES[word]
        elif word in _FILLER_WORDS:
            continue
        else:
            keyword_words.append(word)

    keyword = " ".join(keyword_words).strip()
    return keyword, (extensions or None)


def _get_search_directories() -> list[str]:
    """Returns existing common folders (including OneDrive-redirected ones on Windows)."""
    home = os.path.expanduser("~")
    candidates = []
    for base in (home, os.path.join(home, "OneDrive")):
        for folder in ("Desktop", "Documents", "Downloads"):
            candidates.append(os.path.join(base, folder))

    seen, result = set(), []
    for path in candidates:
        real = os.path.normcase(os.path.realpath(path))
        if os.path.isdir(path) and real not in seen:
            seen.add(real)
            result.append(path)
    return result


def _score_filename(keyword_norm: str, stem_norm: str) -> float:
    """Scores how well a filename matches the spoken keyword (0 = no match)."""
    if not keyword_norm:
        return 0.0
    if stem_norm == keyword_norm:
        return 100.0
    if stem_norm.startswith(keyword_norm):
        return 85.0
    if keyword_norm in stem_norm:
        return 70.0

    tokens = keyword_norm.split()
    if tokens and all(t in stem_norm for t in tokens):
        return 55.0

    # Fuzzy fallback for speech-recognition mistakes ("resum" / "proposel")
    ratio = difflib.SequenceMatcher(None, keyword_norm, stem_norm).ratio()
    if ratio >= 0.75:
        return ratio * 50
    return 0.0


def find_local_documents_ranked(
    keyword: str,
    extensions: set | None = None,
    max_results: int = 5,
    max_depth: int = 6,
    time_limit: float = 8.0,
) -> list[tuple[float, str]]:
    """
    Searches Desktop, Documents and Downloads and returns up to `max_results`
    file paths, best match first (ties broken by most recently modified).
    """
    keyword_norm = _normalize_name(keyword)
    if not keyword_norm:
        return []

    allowed = {e.lower() for e in extensions} if extensions else DOCUMENT_EXTENSIONS
    started = time.time()
    scored = []

    for root_dir in _get_search_directories():
        root_depth = root_dir.rstrip(os.sep).count(os.sep)

        for dirpath, dirnames, filenames in os.walk(root_dir):
            # Prune junk folders and limit depth
            dirnames[:] = [
                d for d in dirnames
                if d.lower() not in _SKIP_DIRS and not d.startswith(".")
            ]
            if dirpath.count(os.sep) - root_depth >= max_depth:
                dirnames[:] = []

            for filename in filenames:
                stem, ext = os.path.splitext(filename)
                if ext.lower() not in allowed or filename.startswith("~$"):
                    continue

                score = _score_filename(keyword_norm, _normalize_name(stem))
                if score > 0:
                    full_path = os.path.join(dirpath, filename)
                    try:
                        mtime = os.path.getmtime(full_path)
                    except OSError:
                        continue
                    scored.append((score, mtime, full_path))

            if time.time() - started > time_limit:
                break
        if time.time() - started > time_limit:
            print("[Search Warning]: Time limit reached, returning best matches so far.")
            break

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [(score, path) for score, _, path in scored[:max_results]]


def find_local_documents(keyword: str, extensions: set | None = None, max_results: int = 5, **kwargs) -> list[str]:
    """Same search, but returns only the file paths."""
    ranked = find_local_documents_ranked(keyword, extensions, max_results, **kwargs)
    return [path for _, path in ranked]


def find_local_document(keyword: str, extensions: set | None = None) -> str | None:
    """
    Returns the single best-matching file path for a spoken query, or None.
    Understands spoken types: 'resume pdf', 'project proposal word', etc.
    """
    clean_keyword, spoken_exts = parse_spoken_file_query(keyword)
    exts = extensions or spoken_exts
    matches = find_local_documents(clean_keyword, extensions=exts, max_results=1)
    return matches[0] if matches else None


# =====================================================================
# LATEST FILE, DOCUMENT TEXT, CLIPBOARD, SCREENSHOT, APPS (NEW)
# =====================================================================

_DATA_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PARTIAL_DOWNLOAD_EXTS = {".crdownload", ".tmp", ".part", ".partial", ".download"}


def find_latest_file(extensions: set | None = None, downloads_only: bool = False, max_depth: int = 3) -> str | None:
    """Returns the most recently modified file in Desktop/Documents/Downloads (or Downloads only)."""
    directories = _get_search_directories()
    if downloads_only:
        directories = [d for d in directories if os.path.basename(d).lower() == "downloads"]

    allowed = {e.lower() for e in extensions} if extensions else DOCUMENT_EXTENSIONS
    newest, newest_time = None, 0.0

    for root_dir in directories:
        root_depth = root_dir.rstrip(os.sep).count(os.sep)
        for dirpath, dirnames, filenames in os.walk(root_dir):
            dirnames[:] = [
                d for d in dirnames
                if d.lower() not in _SKIP_DIRS and not d.startswith(".")
            ]
            if dirpath.count(os.sep) - root_depth >= max_depth:
                dirnames[:] = []
            for filename in filenames:
                ext = os.path.splitext(filename)[1].lower()
                if ext not in allowed or ext in _PARTIAL_DOWNLOAD_EXTS or filename.startswith("~$"):
                    continue
                full_path = os.path.join(dirpath, filename)
                try:
                    modified = os.path.getmtime(full_path)
                except OSError:
                    continue
                if modified > newest_time:
                    newest, newest_time = full_path, modified
    return newest


def extract_document_text(file_path: str, max_chars: int = 6000) -> str | None:
    """Reads text from PDF, DOCX or plain text files. Needs: pip install pypdf python-docx"""
    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(file_path)
            chunks, total = [], 0
            for page in reader.pages:
                page_text = page.extract_text() or ""
                chunks.append(page_text)
                total += len(page_text)
                if total >= max_chars:
                    break
            text = "\n".join(chunks)
        elif ext == ".docx":
            from docx import Document
            text = "\n".join(p.text for p in Document(file_path).paragraphs)
        elif ext in {".txt", ".md", ".csv", ".rtf"}:
            with open(file_path, encoding="utf-8", errors="ignore") as f:
                text = f.read(max_chars * 2)
        else:
            return None
    except ImportError as e:
        print(f"[Document Read Warning]: Missing library ({e}). Run: python -m pip install pypdf python-docx")
        return None
    except Exception as e:
        print(f"[Document Read Warning]: {e}")
        return None

    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_chars] or None


def get_clipboard_text() -> str | None:
    """Reads the current text on the Windows clipboard."""
    try:
        result = subprocess.run(
            [
                "powershell", "-NoProfile", "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw",
            ],
            capture_output=True,
            timeout=10,
        )
        text = result.stdout.decode("utf-8", errors="ignore").strip()
        return text or None
    except Exception as e:
        print(f"[Clipboard Warning]: {e}")
        return None


def take_screenshot() -> str:
    """Saves a timestamped screenshot to the Desktop."""
    folder = next(
        (d for d in _get_search_directories() if os.path.basename(d).lower() == "desktop"),
        os.path.expanduser("~"),
    )
    path = os.path.join(folder, f"Screenshot_{datetime.now():%Y%m%d_%H%M%S}.png")
    try:
        pyautogui.screenshot(path)
        return f"Screenshot saved to {os.path.basename(folder)} as {os.path.basename(path)}."
    except Exception as e:
        return f"Failed to take a screenshot. Error: {e}"


def capture_screen_jpeg(max_width: int = 1600, quality: int = 80) -> bytes | None:
    """The whole screen as JPEG bytes (not saved to disk), shrunk if it is very wide. None on failure."""
    try:
        import io
        image = pyautogui.screenshot().convert("RGB")
        if image.width > max_width:
            image = image.resize((max_width, int(image.height * max_width / image.width)))
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality)
        return buffer.getvalue()
    except Exception as e:
        print(f"[Screen Capture Error]: {e}")
        return None


# ---------------------- application launcher ----------------------

_APP_MAP = {
    "vs code": ("code", "Visual Studio Code"),
    "vscode": ("code", "Visual Studio Code"),
    "visual studio": ("code", "Visual Studio Code"),
    "vs": ("code", "Visual Studio Code"),
    "visual studio code": ("code", "Visual Studio Code"),
    "chrome": ("chrome", "Google Chrome"),
    "google chrome": ("chrome", "Google Chrome"),
    "edge": ("msedge", "Microsoft Edge"),
    "word": ("winword", "Microsoft Word"),
    "excel": ("excel", "Microsoft Excel"),
    "powerpoint": ("powerpnt", "Microsoft PowerPoint"),
    "terminal": ("cmd", "Command Prompt"),
    "command prompt": ("cmd", "Command Prompt"),
    "cmd": ("cmd", "Command Prompt"),
    "powershell": ("powershell", "PowerShell"),
    "file explorer": ("explorer", "File Explorer"),
    "explorer": ("explorer", "File Explorer"),
    "task manager": ("taskmgr", "Task Manager"),
    "paint": ("mspaint", "Paint"),
    "settings": ("ms-settings:", "Settings"),
    "control panel": ("control", "Control Panel"),
}

_FOLDER_MAP = {"downloads": "Downloads", "documents": "Documents", "desktop": "Desktop"}


def open_application(query_lower: str) -> str | None:
    """Opens an app or folder from phrases like 'open vs code' or 'open my project folder'."""
    m = re.match(
        r"^(?:jarvis\s+)?(?:please\s+)?(?:open|launch|start|run)\s+(?:the\s+|my\s+)?(.+?)"
        r"(?:\s+(?:app|application|folder|please))*$",
        query_lower.strip(),
    )
    if not m:
        return None
    name = m.group(1).strip()
    wants_folder = "folder" in query_lower

    if wants_folder and name in {"project", "jarvis project", "jarvis", "this project"}:
        os.startfile(_DATA_DIR)
        return "Opening your project folder."

    if name in _FOLDER_MAP and (wants_folder or name in {"downloads", "documents"}):
        for d in _get_search_directories():
            if os.path.basename(d).lower() == _FOLDER_MAP[name].lower():
                os.startfile(d)
                return f"Opening your {_FOLDER_MAP[name]} folder."

    if name in _APP_MAP:
        command, label = _APP_MAP[name]
        try:
            subprocess.Popen(f'start "" {command}', shell=True)
            return f"Opening {label}."
        except Exception as e:
            return f"I couldn't open {label}. Error: {e}"
    return None


# ---------------------- JSON storage helpers ----------------------

def _load_json(filename: str, default):
    try:
        with open(os.path.join(_DATA_DIR, filename), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save_json(filename: str, data) -> None:
    try:
        with open(os.path.join(_DATA_DIR, filename), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[Storage Warning]: Could not save {filename}: {e}")


# ---------------------- to-do and shopping lists ----------------------

_TODO_FILE = "jarvis_lists.json"
_LIST_NAMES = r"(to do|shopping|grocery|task|work)"


def _canonical_list(name: str | None) -> str:
    name = (name or "to do").strip()
    return "shopping" if name == "grocery" else name


def todo_items(list_name: str = "to do") -> list:
    return _load_json(_TODO_FILE, {}).get(_canonical_list(list_name), [])


def is_list_removal(query: str) -> bool:
    return bool(re.search(r"^(?:please\s+)?(?:clear|empty|erase|delete|remove|take off)\b.*\blist\b", query))


def process_todo_command(query_lower: str, *, confirmed: bool = False) -> str | None:
    """Handles: 'add milk to my shopping list', 'what is on my to do list', 'clear my to do list'."""
    q = query_lower.replace("to-do", "to do").replace("todo", "to do")
    if "list" not in q:
        return None
    data = _load_json(_TODO_FILE, {})

    # Add
    m = re.search(rf"\badd\s+(.+?)\s+(?:to|into|in|on)\s+(?:my\s+|the\s+)?(?:{_LIST_NAMES}\s+)?list\b", q)
    if m:
        item, list_name = m.group(1).strip(), _canonical_list(m.group(2))
        items = data.setdefault(list_name, [])
        if item.lower() in [i.lower() for i in items]:
            return f"{item} is already on your {list_name} list."
        items.append(item)
        _save_json(_TODO_FILE, data)
        return f"Added {item} to your {list_name} list."

    m = re.search(rf"\b{_LIST_NAMES}\s+list\b", q)
    list_name = _canonical_list(m.group(1)) if m else "to do"

    # Clear
    if re.fullmatch(rf"(?:please\s+)?(?:clear|delete|empty|erase)\s+(?:my\s+|the\s+)?(?:{_LIST_NAMES}\s+)?list[.!?]*", q):
        if not confirmed:
            return "Please confirm before clearing the list."
        data[list_name] = []
        _save_json(_TODO_FILE, data)
        return f"Your {list_name} list has been cleared."

    # Read
    if any(w in q for w in ["read", "show", "what", "tell me", "check", "my list"]):
        items = data.get(list_name, [])
        if not items:
            return f"Your {list_name} list is empty."
        item_word = "item" if len(items) == 1 else "items"
        return f"You have {len(items)} {item_word} on your {list_name} list: " + ", ".join(items) + "."
    return None


_ITEM_STOP = {"and", "the", "a", "an", "my", "items", "item", "from", "in", "on", "list"}


def _item_words(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if w not in _ITEM_STOP}


def remove_from_list(query_lower: str, *, confirmed: bool = False) -> str | None:
    """'remove milk sugar and water from my shopping list' -> removes every item made only of those words."""
    q = query_lower.replace("to-do", "to do").replace("todo", "to do")
    m = re.search(
        r"\b(?:remove|delete|take off)\s+(.+?)\s+(?:from|form|off|out of|in|on)\s+(?:my\s+|the\s+)?"
        r"(?:(to do|shopping|grocery|task|work)(?=\s+list\b|\s*$)|list\b)",
        q,
    )
    if not m:
        return None
    item_text, list_name = m.group(1).strip(), _canonical_list(m.group(2))
    wanted = _item_words(item_text)
    if not wanted:
        return None

    data = _load_json(_TODO_FILE, {})
    items = data.get(list_name, [])
    if not confirmed:
        return "Please confirm before removing items."
    remove_all = item_text in {"all", "all them", "all of them", "all items", "everything"}
    kept = [] if remove_all else [i for i in items if not (_item_words(i) and _item_words(i) <= wanted)]
    removed = len(items) - len(kept)
    if not removed:
        return f"I couldn't find {item_text} on your {list_name} list."
    data[list_name] = kept
    _save_json(_TODO_FILE, data)
    word = "item" if removed == 1 else "items"
    return f"Removed {removed} {word} from your {list_name} list."


# ---------------------- reminders ----------------------

_REMINDER_FILE = "jarvis_reminders.json"
_NUM_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "fifteen": 15,
    "twenty": 20, "thirty": 30, "forty": 40, "sixty": 60,
}
_REL_RE = re.compile(
    r"\bin\s+(half an|half a|\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"fifteen|twenty|thirty|forty|sixty)\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)\b"
)
_ABS_RES = [
    re.compile(r"\b(?:at|by)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b(?!\s*(?:minutes?|mins?|hours?|hrs?|seconds?|days?))"),
    re.compile(r"\bfor\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b"),
]


def parse_reminder(query: str) -> tuple[datetime, str] | None:
    """
    'remind me in 20 minutes to pray'   -> (now+20min, 'pray')
    'remind me at 5 pm to call ali'     -> (today 17:00, 'call ali')
    'set an alarm for 6 am tomorrow'    -> (tomorrow 06:00, 'alarm')
    """
    q = re.sub(r"\b([ap])\.\s?m\.?", r"\1m", query.lower())
    now = datetime.now()
    is_alarm = "alarm" in q
    due, span = None, None

    m = _REL_RE.search(q)
    if m:
        amount_text, unit = m.group(1), m.group(2)
        if amount_text.startswith("half"):
            amount = 0.5
        elif amount_text.isdigit():
            amount = int(amount_text)
        else:
            amount = _NUM_WORDS.get(amount_text, 1)
        if unit.startswith("sec"):
            delta = timedelta(seconds=amount)
        elif unit.startswith("min"):
            delta = timedelta(minutes=amount)
        elif unit.startswith(("hour", "hr")):
            delta = timedelta(hours=amount)
        else:
            delta = timedelta(days=amount)
        due, span = now + delta, m.span()
    else:
        m = None
        for rx in _ABS_RES:
            m = rx.search(q)
            if m:
                break
        if not m:
            return None
        hour, minute, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
        if hour > 23 or minute > 59:
            return None

        tomorrow = "tomorrow" in q
        base = (now + timedelta(days=1 if tomorrow else 0)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        if ampm:
            candidates = [hour % 12 + (12 if ampm == "pm" else 0)]
        elif hour > 12 or hour == 0:
            candidates = [hour]
        else:
            candidates = [hour % 12, hour % 12 + 12]
            if "tonight" in q:
                candidates = [candidates[1]]

        moments = [base.replace(hour=c, minute=minute) for c in candidates]
        future = [d for d in moments if d > now]
        if future:
            due = future[0]
        elif tomorrow:
            due = moments[0]
        else:
            due = moments[0] + timedelta(days=1)
        span = m.span()

    message = q[: span[0]] + " " + q[span[1]:]
    message = re.sub(r"\b(tomorrow|tonight|jarvis|please|can you|could you)\b", " ", message)
    message = re.sub(r"\b(remind me|set (?:a |an )?(?:reminder|alarm)(?: for| to)?)\b", " ", message)
    message = re.sub(r"\s+", " ", message).strip()
    message = re.sub(r"^(?:to|that|about|for)\s+", "", message).strip()
    if not message:
        message = "alarm" if is_alarm else "your reminder"
    return due, message


def add_reminder(due: datetime, message: str) -> str:
    reminders = _load_json(_REMINDER_FILE, [])
    reminder_id = max([r.get("id", 0) for r in reminders] + [0]) + 1
    reminders.append({
        "id": reminder_id,
        "due": due.isoformat(timespec="seconds"),
        "message": message,
        "done": False,
    })
    _save_json(_REMINDER_FILE, reminders)

    today = datetime.now().date()
    if due.date() == today:
        day = "today"
    elif due.date() == today + timedelta(days=1):
        day = "tomorrow"
    else:
        day = due.strftime("%A %d %B")
    return f"Reminder set for {due.strftime('%I:%M %p').lstrip('0')} {day}: {message}."


def get_due_reminders() -> list[str]:
    """Returns messages of reminders that are due now (and marks them done)."""
    reminders = _load_json(_REMINDER_FILE, [])
    if not reminders:
        return []
    now = datetime.now()
    due_messages, changed = [], False
    for r in reminders:
        if r.get("done"):
            continue
        try:
            if datetime.fromisoformat(r["due"]) <= now:
                due_messages.append(r["message"])
                r["done"] = True
                changed = True
        except Exception:
            r["done"] = True
            changed = True
    if changed:
        _save_json(_REMINDER_FILE, [r for r in reminders if not r.get("done")])
    return due_messages


def get_pending_reminders() -> list[tuple[datetime, str]]:
    pending = []
    for r in _load_json(_REMINDER_FILE, []):
        if not r.get("done"):
            try:
                pending.append((datetime.fromisoformat(r["due"]), r["message"]))
            except Exception:
                continue
    return sorted(pending)


def list_reminders() -> str:
    pending = get_pending_reminders()
    if not pending:
        return "You have no pending reminders."
    parts = [f"{msg} at {due.strftime('%I:%M %p').lstrip('0')} on {due.strftime('%A')}" for due, msg in pending[:5]]
    return f"You have {len(pending)} pending reminders: " + "; ".join(parts) + "."


def clear_reminders() -> str:
    _save_json(_REMINDER_FILE, [])
    return "All reminders have been cleared."


def process_reminder_command(query_lower: str) -> str | None:
    """'remind me in 20 minutes to pray', 'set an alarm for 6 am', 'list my reminders', 'clear reminders'."""
    q = query_lower
    if re.search(r"\b(clear|delete|cancel|remove)\b.*\breminders?\b", q):
        return clear_reminders()
    if re.search(r"\b(list|show|read|what are|what is|check|any)\b.*\b(reminders?|alarms?)\b", q) and not re.search(
        r"\b(remind me|set)\b", q
    ):
        return list_reminders()
    if re.search(r"\b(remind me|set (?:a |an )?(?:reminder|alarm))\b", q):
        parsed = parse_reminder(q)
        if not parsed:
            return "Sorry, I couldn't understand the time. Try saying: remind me in 20 minutes to pray."
        return add_reminder(*parsed)
    return None


# =====================================================================
# EXISTING FUNCTIONS
# =====================================================================

def get_current_location() -> dict:
    """Fetches user's current city and region based on public IP address."""
    try:
        response = requests.get('https://ipapi.co/json/', timeout=5)
        if response.status_code == 200:
            data = response.json()
            return {
                "city": data.get("city", "Rohri"),
                "region": data.get("region", "Sindh"),
                "country": data.get("country_name", "Pakistan")
            }
    except Exception as e:
        print(f"[Location Error]: {e}")
    
    return {"city": "Rohri", "region": "Sindh", "country": "Pakistan"}


def focus_and_close_tab() -> bool:
    """Finds active browser windows, brings them to the foreground, and sends Ctrl+W."""
    try:
        browsers = [
            win
            for win in gw.getAllWindows()
            if any(
                b in win.title.lower()
                for b in ["chrome", "edge", "firefox", "brave"]
            )
        ]

        if browsers:
            browser = browsers[0]
            if browser.isMinimized:
                browser.restore()
            browser.activate()
            pyautogui.sleep(0.2)
            pyautogui.hotkey("ctrl", "w")
            return True
        else:
            pyautogui.hotkey("ctrl", "w")
            return True
    except Exception as e:
        print(f"[System Task Warning]: {e}")
        pyautogui.hotkey("ctrl", "w")
        return True


def close_all_browser_tabs() -> str:
    """Closes all active browser processes (Chrome, Edge, Firefox, Brave) instantly."""
    browser_exes = ["chrome.exe", "msedge.exe", "firefox.exe", "brave.exe"]
    closed_any = False

    for exe in browser_exes:
        result = os.system(f"taskkill /f /im {exe} >nul 2>&1")
        if result == 0:
            closed_any = True

    if closed_any:
        return "Closed all browser windows and tabs."
    
    pyautogui.hotkey("ctrl", "shift", "w")
    return "Attempted to close active browser tabs."


def create_new_folder(query: str) -> str:
    """Creates a new folder on Desktop or current working directory."""
    desktop_path = os.path.join(os.path.expanduser("~"), "Desktop")
    folder_name = "New Folder"

    if "named" in query:
        folder_name = query.split("named")[-1].strip()
    elif "called" in query:
        folder_name = query.split("called")[-1].strip()

    target_path = os.path.join(desktop_path, folder_name)
    
    counter = 1
    original_path = target_path
    while os.path.exists(target_path):
        target_path = f"{original_path}_{counter}"
        counter += 1

    try:
        os.makedirs(target_path)
        return f"Successfully created folder '{os.path.basename(target_path)}' on your Desktop."
    except Exception as e:
        return f"Failed to create folder. Error: {str(e)}"


def get_system_specifications() -> str:
    """Gathers local hardware specs (OS, CPU, RAM, Architecture)."""
    uname = platform.uname()
    ram_gb = round(psutil.virtual_memory().total / (1024**3), 1)
    cpu_cores = psutil.cpu_count(logical=False)
    cpu_threads = psutil.cpu_count(logical=True)
    return (
        f"Your system is running {uname.system} {uname.release} ({uname.machine}). "
        f"Processor: {uname.processor} with {cpu_cores} physical cores and {cpu_threads} logical threads. "
        f"Total RAM installed: {ram_gb} gigabytes."
    )


def clean_temp_files() -> str:
    """Cleans temporary files from user %TEMP% and system Temp directories without permission crashes."""
    deleted_files = 0
    freed_bytes = 0

    temp_folders = [tempfile.gettempdir(), r"C:\Windows\Temp"]

    for folder in temp_folders:
        if not os.path.exists(folder):
            continue

        try:
            items = os.listdir(folder)
        except PermissionError:
            print(f"[System Task Warning]: Access denied to '{folder}'. Skipping folder.")
            continue
        except Exception as e:
            print(f"[System Task Warning]: Could not read '{folder}': {e}")
            continue

        for item in items:
            item_path = os.path.join(folder, item)
            try:
                if os.path.isfile(item_path) or os.path.islink(item_path):
                    file_size = os.path.getsize(item_path)
                    os.unlink(item_path)
                    deleted_files += 1
                    freed_bytes += file_size
                elif os.path.isdir(item_path):
                    dir_size = sum(
                        os.path.getsize(os.path.join(dirpath, filename))
                        for dirpath, _, filenames in os.walk(item_path)
                        for filename in filenames
                        if os.path.exists(os.path.join(dirpath, filename))
                    )
                    shutil.rmtree(item_path)
                    deleted_files += 1
                    freed_bytes += dir_size
            except Exception:
                continue

    freed_mb = round(freed_bytes / (1024 * 1024), 1)
    if deleted_files > 0:
        return f"Cleanup complete. Removed {deleted_files} temporary items and freed approximately {freed_mb} megabytes of space."
    return "Temporary folders are already clean, Sir."


def process_system_command(query: str) -> str | None:
    """Handles local OS actions, application management, and system diagnostics."""
    query_lower = query.lower()

    if re.fullmatch(r"close w[?.!]*", query_lower.strip()):
        return "Please say close WhatsApp tab, close window, or the full app name."
    if re.match(r"^(?:calculate|compute)\b", query_lower) or re.fullmatch(r"(?:what is|what's) [0-9.()+*/ -]+", query_lower):
        from modules.arithmetic import calculate
        try:
            return calculate(query_lower)
        except (ValueError, SyntaxError, ZeroDivisionError, OverflowError):
            return "I couldn't calculate that. Use numbers with plus, minus, times, or divided by. Division by zero is not supported."

    # --- 0. Productivity: reminders, lists, screenshot, app launcher ---
    reminder_resp = process_reminder_command(query_lower)
    if reminder_resp:
        return reminder_resp

    list_remove_resp = remove_from_list(query_lower)
    if list_remove_resp:
        return list_remove_resp

    if re.search(r"\b(?:to[\s-]?do|todo|shopping|grocery|task|work)\s+list\b|\bmy list\b", query_lower):
        todo_resp = process_todo_command(query_lower)
        if todo_resp:
            return todo_resp

    if re.search(r"\b(?:screenshot|screen shot|capture (?:the )?screen)\b", query_lower):
        return take_screenshot()

    app_resp = open_application(query_lower)
    if app_resp:
        return app_resp

    # --- 1. Folder Creation (and a safe refusal for delete requests) ---
    # "delete new folder" used to CREATE a folder because it contains "new folder".
    # JARVIS never deletes files or folders by voice: one misheard word could remove the wrong thing.
    if re.search(r"\b(delete|remove|erase)\b.*\b(folders?|files?)\b", query_lower) and not re.search(
        r"\b(temp|temporary|cache)\b", query_lower
    ):
        return "For safety I don't delete files or folders by voice. Say open File Explorer and delete it yourself."

    if any(k in query_lower for k in ["create folder", "create a folder", "new folder", "make a folder"]):
        return create_new_folder(query_lower)

    # --- 2. System Hardware Specifications ---
    elif any(k in query_lower for k in ["specification", "system specs", "laptop specs", "computer specs", "specs of my"]):
        return get_system_specifications()

    # --- 3. Strict Date & Tomorrow Query Handlers ---
    elif any(phrase in query_lower for phrase in ["day tomorrow", "tomorrow day", "what is the day tomorrow", "day is tomorrow"]):
        tomorrow = datetime.now() + timedelta(days=1)
        return f"Tomorrow is {tomorrow.strftime('%A, %B %d, %Y')}."

    elif any(phrase in query_lower for phrase in ["what date is it", "what is today's date", "today's date", "current date", "what is the day today", "what day is it today", "what is the date", "what's the date"]):
        today = datetime.now()
        return f"Today is {today.strftime('%A, %B %d, %Y')}."

    elif re.fullmatch(r"(?:and |please )?(?:what(?:'s| is) (?:the )?(?:current )?time|what time is it|tell me (?:the )?time|current time)(?: now| please| today)?[?.!]*", query_lower.strip()):
        return f"The time is {datetime.now().strftime('%I:%M %p').lstrip('0')}."

    # --- 4. Tab & Window Closing Handlers ---
    elif re.search(r"\bclose\s+(?:all\s+)?(?:the\s+)?(?:browser\s+)?(?:tabs|windows)\b", query_lower) or any(
        k in query_lower
        for k in [
            "close all tabs",
            "close browser",
            "close chrome",
            "close all browser tabs",
            "close all windows",
            "close tabs",
        ]
    ):
        return close_all_browser_tabs()

    elif any(
        k in query_lower
        for k in [
            "close youtube",
            "close wikipedia",
            "close whatsapp",
            "close tab",
            "close active tab",
            "exit tab",
            "close music",
            "stop music",
            "close video",
            "now close the music",
            "close the music",
        ]
    ):
        focus_and_close_tab()
        return "Closing active tab."

    elif any(k in query_lower for k in ["close email", "close mailbox", "close gmail"]):
        focus_and_close_tab()
        return "Closing mail tab."

    elif any(k in query_lower for k in ["close calculator", "close calc"]):
        os.system("taskkill /f /im calculatorapp.exe >nul 2>&1")
        os.system("taskkill /f /im calc.exe >nul 2>&1")
        return "Calculator closed."

    elif "close notepad" in query_lower:
        os.system("taskkill /f /im notepad.exe >nul 2>&1")
        return "Notepad closed."

    elif any(
        k in query_lower
        for k in [
            "close it",
            "close this",
            "close window",
            "close active window",
            "close app",
        ]
    ):
        pyautogui.hotkey("alt", "f4")
        return "Closing active window."

    # --- 5. Navigation Shortcuts ---
    elif any(k in query_lower for k in ["go back", "back page", "previous page"]):
        pyautogui.press("browserback")
        return "Going back."

    elif any(k in query_lower for k in ["go forward", "forward page"]):
        pyautogui.press("browserforward")
        return "Going forward."

    # --- 6. Master Volume & Hardware Controls ---
    elif any(
        k in query_lower
        for k in [
            "volume down",
            "decrease volume",
            "lower volume",
            "lower the volume",
            "turn down volume",
            "reduce volume",
            "reduce voice",
            "decrease voice",
            "lower voice",
        ]
    ):
        pyautogui.press("volumedown", presses=5)
        return "Decreasing system volume."
    elif any(
        k in query_lower
        for k in [
            "volume up",
            "increase volume",
            "increase the volume",
            "raise volume",
            "turn up volume",
            "louder",
        ]
    ):
        pyautogui.press("volumeup", presses=5)
        return "Increasing system volume."

    elif re.search(r"\b(?:un)?mute\b", query_lower):
        pyautogui.press("volumemute")
        return "Toggling mute."

    # --- 7. Application Launchers ---
    elif re.search(r"\b(?:calculator|calc)\b", query_lower):
        os.system("start calc.exe")
        return "Opening Calculator."

    elif re.search(r"\bnotepad\b", query_lower):
        os.system("start notepad.exe")
        return "Opening Notepad."

    # --- 8. Hardware Diagnostics & Maintenance ---
    elif any(
        k in query_lower
        for k in [
            "clean temp",
            "clean temporary file",
            "clean temporary files",
            "clean temporary",
            "clear temp",
            "cleanup system",
            "clean cache",
        ]
    ):
        return clean_temp_files()

    elif "battery" in query_lower:
        battery = psutil.sensors_battery()
        if battery:
            plugged = (
                "plugged in" if battery.power_plugged else "not plugged in"
            )
            return (
                f"Your battery is at {battery.percent}% and currently {plugged}."
            )
        return "Could not retrieve battery information."

    elif re.search(r"\bcpu\b", query_lower) or "processor usage" in query_lower:
        usage = psutil.cpu_percent(interval=0.5)
        return f"CPU utilization is currently at {usage}%."

    elif any(
        k in query_lower
        for k in ["ram usage", "memory usage", "check ram", "check memory"]
    ):
        ram = psutil.virtual_memory()
        used_gb = round(ram.used / (1024**3), 1)
        total_gb = round(ram.total / (1024**3), 1)
        return f"System memory usage is at {ram.percent}%. You are using {used_gb} gigabytes out of {total_gb} gigabytes."

    elif any(
        k in query_lower
        for k in ["disk space", "storage space", "hard drive", "check disk"]
    ):
        disk = psutil.disk_usage("C:\\")
        free_gb = round(disk.free / (1024**3), 1)
        total_gb = round(disk.total / (1024**3), 1)
        return f"Drive C has {free_gb} gigabytes free out of {total_gb} gigabytes total."

    return None
