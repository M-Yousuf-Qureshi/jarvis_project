from functools import wraps
import datetime
import mimetypes
import os
import re
import smtplib
import sys
import threading
import time
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import psutil

import config
from modules.ai_engine import ask_gemini as _ask_gemini_raw, ask_gemini_with_image, generate_draft
from modules import contacts, prayer
from modules.email_tasks import (
    count_unread,
    fetch_emails,
    is_noreply_address,
    mark_all_read,
    mark_email,
    read_unread_emails,
    resolve_recipient,
    send_email,
    send_reply,
)
from modules.stt_engine import listen_for_command, take_command, submit_typed_command, last_input_was_typed
from modules.command_text import normalize_command
from modules.arithmetic import calculate
from modules.system_tasks import (
    capture_screen_jpeg,
    extract_document_text,
    find_latest_file,
    find_local_documents_ranked,
    get_clipboard_text,
    get_current_location,
    get_due_reminders,
    get_pending_reminders,
    parse_reminder,
    parse_spoken_file_query,
    process_system_command,
    is_list_removal,
    remove_from_list,
    process_todo_command,
    todo_items,
)
from modules.proactive import (
    add_scheduled,
    describe_due,
    is_proactive_command,
    is_schedule_command,
    parse_scheduled_message,
    process_proactive_command,
    start_proactive_watcher,
)
from modules.tts_engine import speak
from modules.web_tasks import (
    get_weather_info,
    process_web_command,
    resolve_whatsapp_phone,
    send_whatsapp_file,
    send_whatsapp_message,
)

# One voice at a time: reminders (background thread) and normal replies used to
# collide with "TTS Audio Error: run loop already started". This lock fixes that.
from modules import tts_engine as _tts_engine

_speak_lock = threading.RLock()
_raw_speak = _tts_engine.speak


def speak(text):
    with _speak_lock:
        return _raw_speak(text)


_tts_engine.speak = speak  # modules imported after main (like gui.py) get the safe version

USER_NAME = os.getenv("JARVIS_USER_NAME", "Sir")

# Gmail rejects attachments larger than 25 MB
MAX_ATTACHMENT_MB = 25


# =====================================================================
# GEMINI FALLBACK WITH A CAPABILITY HINT (FIX)
# Plain chat questions go to Gemini. Before this fix Gemini answered
# "I can't send files" because it did not know what JARVIS can do.
# gui.py calls main.ask_gemini, so it gets this version automatically.
# Summaries and clipboard prompts use _ask_gemini_raw (no hint added).
# =====================================================================

_CAPABILITY_HINT = (
    "You are JARVIS, a voice assistant running on the user's Windows PC. "
    "Reply in one or two short spoken sentences with no markdown. "
    "JARVIS itself can: email or WhatsApp a local file (say 'send <file name> to <contact>' "
    "or 'send <file name> to <contact> on WhatsApp'), write and send emails and WhatsApp "
    "messages, read unread emails, summarize a document or the clipboard, set reminders, "
    "keep to-do and shopping lists, take screenshots, open apps, control the volume, and "
    "give a morning briefing. If the user seems to want one of these, tell them the exact "
    "phrase to say instead of saying you cannot do it. Otherwise answer normally."
)


def ask_gemini(query: str) -> str:
    """General question fallback: Gemini plus a short list of what JARVIS can do."""
    if re.fullmatch(r"(?:hello|hi|hey|how are you|how are you doing)[ ?!.]*", query.lower().strip()):
        return "I'm ready to help. What would you like me to do?"
    if re.fullmatch(r"(?:tell me about|what do you know about) (?:me|myself)[ ?!.]*", query.lower().strip()):
        return f"I know your configured name is {USER_NAME}. I don't have a personal profile about you."
    return _ask_gemini_raw(f"{_CAPABILITY_HINT}\n\nUser said: {query}")


# =====================================================================
# LOG FILE: everything printed to the terminal is also saved to jarvis.log
# =====================================================================

_LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jarvis.log")
_logging_active = False


class _Tee:
    """Copies everything written to stdout/stderr into the log file with timestamps."""

    def __init__(self, stream, log_file, lock):
        self._stream = stream
        self._log = log_file
        self._lock = lock
        self._line_start = True

    def write(self, data):
        if self._stream is not None:
            try:
                self._stream.write(data)
            except Exception:
                pass
        if not data:
            return 0
        try:
            with self._lock:
                out = []
                for part in data.splitlines(keepends=True):
                    if self._line_start:
                        out.append(time.strftime("[%Y-%m-%d %H:%M:%S] "))
                    out.append(part)
                    self._line_start = part.endswith("\n")
                self._log.write("".join(out))
                self._log.flush()
        except Exception:
            pass
        return len(data)

    def flush(self):
        try:
            if self._stream is not None:
                self._stream.flush()
            self._log.flush()
        except Exception:
            pass

    # A windowed EXE (console=False) has no stdout/stderr at all (they are None).
    # Libraries sometimes call isatty() or read .encoding; answer safely instead of crashing.
    def isatty(self):
        try:
            return bool(self._stream is not None and self._stream.isatty())
        except Exception:
            return False

    @property
    def encoding(self):
        return getattr(self._stream, "encoding", None) or "utf-8"

    def __getattr__(self, name):
        return getattr(self._stream, name)


def setup_logging() -> None:
    """Starts saving terminal output to jarvis.log (rotates the file above 2 MB)."""
    global _logging_active
    if _logging_active:
        return
    try:
        if os.path.isfile(_LOG_PATH) and os.path.getsize(_LOG_PATH) > 2 * 1024 * 1024:
            os.replace(_LOG_PATH, _LOG_PATH + ".1")
        log_file = open(_LOG_PATH, "a", encoding="utf-8", errors="replace")
        lock = threading.Lock()
        sys.stdout = _Tee(sys.stdout, log_file, lock)
        sys.stderr = _Tee(sys.stderr, log_file, lock)
        _logging_active = True
        print("========== JARVIS session started ==========")
    except Exception as e:
        print(f"[Log Warning]: Could not start log file: {e}")


setup_logging()


# =====================================================================
# SAFER CONFIRMATIONS AND EXIT DETECTION
# =====================================================================

_NEGATIVE_RE = re.compile(
    r"\b(no|nope|nah|don'?t|do not|dont|cancel|stop|never|abort|negative|not now|wait|hold on)\b"
)
_AFFIRM_RE = re.compile(
    r"\b(yes|yeah|yep|yup|sure|ok|okay|proceed|send|confirm|confirmed|go ahead|correct|affirmative|do it)\b"
)


def is_affirmative(text: str | None) -> bool:
    """True only for a clear yes. 'don't send it' or 'no' are never treated as yes."""
    t = (text or "").lower().strip()
    if not t or t == "none":
        return False
    if _NEGATIVE_RE.search(t):
        return False
    return bool(_AFFIRM_RE.search(t))


def is_cancel_reply(text: str | None) -> bool:
    """True for 'cancel', 'no', 'never mind', 'forget it' (used when asking for a file name again)."""
    t = (text or "").lower().strip()
    return bool(_NEGATIVE_RE.search(t) or re.search(r"\b(never mind|nevermind|forget it|leave it)\b", t))


_EXIT_RE = re.compile(r"\b(exit|quit|bye|goodbye|shutdown|shut down)\b")
_STOP_RE = re.compile(r"^(?:jarvis\s+)?stop(?:\s+(?:jarvis|listening|everything|now))?$|^jarvis\s+stop$")


def is_exit_command(query_lower: str) -> bool:
    """Whole-word exit detection. Long sentences never trigger it, so file names are safe."""
    q = (query_lower or "").strip()
    if len(q.split()) > 6:
        return False
    return bool(_EXIT_RE.search(q) or _STOP_RE.match(q))


def greet_user() -> None:
    hour = datetime.datetime.now().hour
    period = (
        "Morning"
        if 0 <= hour < 12
        else ("Afternoon" if 12 <= hour < 18 else "Evening")
    )
    speak(f"Good {period} {USER_NAME}! Systems online.")
    speak("I am JARVIS Sir, your personal assistant. How can I assist you today?")


class TaskInterrupted(Exception):
    """Unwind a multi-step task without executing its pending action."""


def interruptible_task(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except TaskInterrupted:
            return None
    return wrapped


def get_valid_input(prompt_text: str, max_retries: int = 3, *, spoken_confirmation: bool = False) -> str | None:
    for attempt in range(max_retries):
        speak(prompt_text)
        time.sleep(0.4)

        user_input = normalize_command(take_command(start_timeout=20))
        if is_exit_command(user_input):
            submit_typed_command(user_input)
            raise TaskInterrupted()
        if user_input in {"cancel", "cancel task", "never mind", "nevermind", "forget it", "done"}:
            speak("Task cancelled.")
            raise TaskInterrupted()
        navigation_prompt = any(part in prompt_text for part in (
            "What would you like to do?", "Say reply,", "Which email do you mean?", "Should I mark all", "recipient", "Who would", "file name", "Which document", "Should I send"))
        new_command = bool(re.search(
            r"^(?:what is (?:on my screen|the date)|explain this error|(?:current |currcent )?weather|"
            r"tell me about .*specification|(?:open|close|play|send|show my contacts|add contact|prayer times|raise volume)\b)", user_input))
        recipient_prompt = "recipient" in prompt_text or "Who would" in prompt_text
        recipient_reply = recipient_prompt and bool(re.fullmatch(r"send it to .+", user_input))
        if navigation_prompt and new_command and not recipient_reply:
            submit_typed_command(user_input)
            raise TaskInterrupted()
        if spoken_confirmation and last_input_was_typed() and is_affirmative(user_input):
            speak("Please say yes aloud to confirm.")
            continue
        if user_input != "none" and user_input.strip():
            return user_input

        if attempt < max_retries - 1:
            speak("I didn't catch that. Please try speaking again.")

    return None


# =====================================================================
# EMAIL WITH ATTACHMENT
# =====================================================================

def send_email_with_attachment(
    to_email: str, subject: str, body: str, file_path: str | None = None
) -> bool:
    """Sends an email via Gmail SMTP with an optional file attachment."""
    try:
        if file_path:
            if not os.path.isfile(file_path):
                print(f"[Email Attachment Error]: File not found: {file_path}")
                return False
            size_mb = os.path.getsize(file_path) / (1024 * 1024)
            if size_mb > MAX_ATTACHMENT_MB:
                print(f"[Email Attachment Error]: File is {size_mb:.1f} MB (limit {MAX_ATTACHMENT_MB} MB).")
                return False

        msg = MIMEMultipart()
        msg["From"] = config.SENDER_EMAIL
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        if file_path:
            mime_type, _ = mimetypes.guess_type(file_path)
            main_type, sub_type = (mime_type or "application/octet-stream").split("/", 1)
            with open(file_path, "rb") as attachment:
                part = MIMEBase(main_type, sub_type)
                part.set_payload(attachment.read())
            encoders.encode_base64(part)
            part.add_header(
                "Content-Disposition", "attachment", filename=os.path.basename(file_path)
            )
            msg.attach(part)

        with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as server:
            server.starttls()
            server.login(config.SENDER_EMAIL, config.SENDER_PASSWORD)
            server.sendmail(config.SENDER_EMAIL, to_email, msg.as_string())
        return True
    except Exception as e:
        print(f"[Email Attachment Error]: {e}")
        return False


# =====================================================================
# DOCUMENT EMAIL / WHATSAPP FLOWS
# =====================================================================

_DOC_TRIGGER_WORDS = r"\b(send|email|mail|share|please|jarvis)\b"
_CHANNEL_PHRASES = r"\b(?:on|via|through|in|by|using|over)\s+(?:whatsapp|whats app|gmail|mail|email)\b"
# FIX: "me" added so "send me cover letter pdf" -> "cover letter pdf"
_LEADING_FILLER = r"^(?:(?:now|then|also|and|okay|ok|please|jarvis|me)\s+)+"


def _clean_recipient(text: str) -> str:
    """
    'send it to syed soheb' -> 'syed soheb'
    'to ali'                -> 'ali'
    'myself'                -> 'myself'
    """
    t = (text or "").lower().strip()
    t = re.sub(_CHANNEL_PHRASES, " ", t)
    t = re.sub(r"\b(whatsapp|whats app)\b", " ", t)
    t = re.sub(
        r"^(?:(?:please|jarvis|now|then|okay|ok)\s+)*"
        r"(?:(?:send|email|mail|share)\s+)?"
        r"(?:(?:it|this|that|the file|the document|the pdf)\s+)?"
        r"(?:to\s+)?",
        "",
        t,
    )
    t = re.sub(r"\s+(please|now)$", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if t in {"my", "me", "my self", "mine", "myself please"}:
        return "myself"
    return t


def _split_file_and_recipient(query: str) -> tuple[str, str]:
    """
    'send resume pdf to ali on whatsapp'    -> ('resume pdf', 'ali')
    'now send pdf document to through whatsapp' -> ('pdf document', '')
    'send me cover letter pdf'              -> ('cover letter pdf', '')
    """
    q = query.lower()
    q = re.sub(_CHANNEL_PHRASES, " ", q)
    q = re.sub(r"\b(whatsapp|whats app)\b", " ", q)
    q = re.sub(_DOC_TRIGGER_WORDS, " ", q)
    q = re.sub(r"\s+", " ", q).strip()

    file_part, recipient = q, ""
    if " to " in f" {q} ":
        file_part, _, recipient = f" {q} ".rpartition(" to ")
    file_part = re.sub(_LEADING_FILLER, "", file_part.strip())
    return file_part.strip(), _clean_recipient(recipient)


def _resolve_document_recipient(recipient_text: str) -> str | None:
    """Resolves a spoken name (or 'myself') to an email address."""
    clean = recipient_text.lower().strip()
    if clean in ["myself", "me", "my self", "my email", "my own email"]:
        return getattr(config, "SENDER_EMAIL", None)
    address = resolve_recipient(recipient_text)
    return address if address and "@" in address else None


def handle_document_email_flow(initial_query: str = "") -> None:
    """Finds a local file by voice and emails it to a contact."""
    file_text, recipient_text = _split_file_and_recipient(initial_query)

    # If the spoken file name is empty (e.g. only "send document"), ask for it
    keyword, _ = parse_spoken_file_query(file_text)
    if not keyword:
        file_text = get_valid_input("What document or file would you like to send?")
        if not file_text:
            speak("No file name provided. Cancelling operation.")
            return

    speak("Searching your files...")
    file_path = _resolve_file(file_text)
    if not file_path:
        return

    file_name = os.path.basename(file_path)

    if not recipient_text:
        recipient_text = _clean_recipient(get_valid_input(f"Found {file_name}. Who is the recipient?") or "")
        if not recipient_text:
            speak("No recipient specified. Cancelling operation.")
            return
    else:
        speak(f"Found {file_name}.")

    to_email = _resolve_document_recipient(recipient_text)
    if not to_email:
        speak(f"I couldn't resolve an email address for {recipient_text}.")
        return

    subject = f"Document: {file_name}"
    body = f"Hello, please find attached the requested document: {file_name}."

    confirmation = get_valid_input(
        f"I will send {file_name} to {recipient_text}. Should I proceed?", spoken_confirmation=True
    )

    if is_affirmative(confirmation):
        speak("Dispatching email with attachment...")
        if send_email_with_attachment(to_email, subject, body, file_path):
            speak(f"Document successfully sent to {recipient_text}!")
        else:
            speak(
                "Failed to send the email. The file may be larger than 25 megabytes, "
                "or please check your credentials."
            )
    else:
        speak("Operation cancelled.")


def handle_document_whatsapp_flow(initial_query: str = "") -> None:
    """Finds a local file by voice and sends it to a contact on WhatsApp."""
    file_text, recipient_text = _split_file_and_recipient(initial_query)

    keyword, _ = parse_spoken_file_query(file_text)
    if not keyword:
        file_text = get_valid_input("What document or file would you like to send?")
        if not file_text:
            speak("No file name provided. Cancelling operation.")
            return

    speak("Searching your files...")
    file_path = _resolve_file(file_text)
    if not file_path:
        return

    file_name = os.path.basename(file_path)

    if not recipient_text:
        recipient_text = _clean_recipient(get_valid_input(f"Found {file_name}. Who should I send it to on WhatsApp?") or "")
        if not recipient_text:
            speak("No recipient specified. Cancelling operation.")
            return
    else:
        speak(f"Found {file_name}.")

    if not resolve_whatsapp_phone(recipient_text):
        speak(f"I couldn't find a WhatsApp number for {recipient_text}. Please add them to your contacts list and try again.")
        return

    confirmation = get_valid_input(
        f"I will send {file_name} to {recipient_text} on WhatsApp. Should I proceed?", spoken_confirmation=True
    )

    if is_affirmative(confirmation):
        speak(
            "Opening WhatsApp Web. Please do not touch the keyboard or mouse "
            "for about thirty seconds."
        )
        if send_whatsapp_file(recipient_text, file_path):
            speak(f"Document sent to {recipient_text} on WhatsApp!")
        else:
            speak(
                "I couldn't send the file on WhatsApp. Please make sure WhatsApp Web "
                "is logged in and the file is under 100 megabytes."
            )
    else:
        speak("Operation cancelled.")


DOCUMENT_TRIGGERS = [
    "send document", "email document", "send file", "email file",
    "send doc", "email doc", "send my resume", "send resume",
    "email resume", "email my resume", "send pdf", "email pdf",
    "send word file", "send excel", "send the file", "send the document",
    "whatsapp file", "whatsapp document", "whatsapp pdf", "whatsapp resume",
    "send my latest download", "send latest download", "send the latest download",
    "send my latest file", "send latest file", "send the latest file",
    "send my newest file", "send newest file", "send the newest file",
    "send my latest pdf", "send latest pdf", "send the latest pdf",
    "email latest", "email my latest", "send last download", "send my last download",
]

# FIX: looser routing. "send recent PDF", "send me cover letter PDF" and
# "send research article to myself on WhatsApp" now reach the file flow
# instead of falling through to Gemini.
_SEND_START_RE = re.compile(
    r"^(?:(?:jarvis|please|now|then|also|and|okay|ok)\s+)*(?:send|email|mail|share|whatsapp)\b"
)
_FILE_WORD_RE = re.compile(
    r"\b(pdf|file|files|document|documents|doc|docx|word|excel|spreadsheet|ppt|powerpoint|"
    r"presentation|resume|cv|cover letter|report|invoice|image|picture|photo|zip|"
    r"download|downloads|screenshot|article|paper|assignment|proposal)\b"
)
_MESSAGE_WORD_RE = re.compile(r"\b(message|text|msg|sms)\b")
_EMAIL_COMPOSE_RE = re.compile(r"\b(?:send|write)\s+(?:an?\s+)?email\b|\bmail someone\b|\bemail send\b")


def is_document_command(query_lower: str) -> bool:
    """True if the spoken command is a request to send a local file."""
    q = (query_lower or "").strip()
    if any(cmd in q for cmd in DOCUMENT_TRIGGERS):
        return True
    return bool(
        _SEND_START_RE.match(q)
        and _FILE_WORD_RE.search(q)
        and not _MESSAGE_WORD_RE.search(q)
        and not _EMAIL_COMPOSE_RE.search(q)
    )


def handle_document_command(query: str) -> None:
    """Routes a file-sending command to WhatsApp if mentioned, otherwise to email."""
    if "whatsapp" in query.lower() or "whats app" in query.lower():
        handle_document_whatsapp_flow(initial_query=query)
    else:
        handle_document_email_flow(initial_query=query)


# =====================================================================
# SMART FILE PICKER, SUMMARIES, CLIPBOARD, BRIEFING, REMINDER ALERTS
# =====================================================================

_LATEST_WORDS = {"latest", "newest", "recent", "recently", "last"}
_DOWNLOAD_WORDS = {"download", "downloads", "downloaded"}
# Strong words are checked first so "the second one" is not read as "one"
_ORDINALS_STRONG = [("first", "1st"), ("second", "2nd"), ("third", "3rd")]
_ORDINALS_WEAK = [("one", "1"), ("two", "2"), ("three", "3")]

# FIX: spoken names that usually mean the same file ("resume" is often saved as "CV")
_SYNONYMS = {
    "resume": ["cv", "curriculum vitae"],
    "cv": ["resume"],
    "letter": ["cover letter"],
}
# Words too common to search on their own in the loose fallback
_GENERIC_TOKENS = {"copy", "new", "old", "final", "version", "sir", "jarvis", "that", "this", "with"}


def _parse_choice(reply: str | None, count: int) -> int | None:
    """Turns 'the second one' into index 1. Returns None for cancel or unclear answers."""
    t = (reply or "").lower().strip()
    if not t or t == "none" or _NEGATIVE_RE.search(t):
        return None
    for table in (_ORDINALS_STRONG, _ORDINALS_WEAK):
        for index, words in enumerate(table[:count]):
            if any(re.search(rf"\b{re.escape(w)}\b", t) for w in words):
                return index
    if re.search(r"\b(latest|newest|recent)\b", t):
        return 0
    return None


def _keyword_variants(keyword: str) -> list[str]:
    """'my resume' -> ['my cv', 'my curriculum vitae'] (one word swapped at a time)."""
    words = keyword.split()
    variants = []
    for i, w in enumerate(words):
        for alt in _SYNONYMS.get(w, []):
            variants.append(" ".join(words[:i] + [alt] + words[i + 1:]))
    return variants[:3]


def _search_with_fallbacks(keyword: str, extensions, loose: bool) -> tuple[list, bool]:
    """
    Exact search first, then synonyms, then (if loose) each word on its own.
    Returns (matches, is_loose_match). Loose matches must be confirmed by the user.
    """
    matches = find_local_documents_ranked(keyword, extensions=extensions, max_results=3)
    if matches:
        return matches, False

    for variant in _keyword_variants(keyword):
        matches = find_local_documents_ranked(variant, extensions=extensions, max_results=3)
        if matches:
            return matches, False

    if not loose:
        return [], False

    tokens = [t for t in keyword.split() if len(t) > 2 and t not in _GENERIC_TOKENS]
    found: dict[str, float] = {}
    for token in tokens[:3]:
        for score, path in find_local_documents_ranked(token, extensions=extensions, max_results=3):
            found[path] = max(score, found.get(path, 0.0))
    ranked = sorted(((s, p) for p, s in found.items()), reverse=True)[:3]
    return ranked, bool(ranked)


def _pick_file(file_text: str, loose: bool = False) -> tuple[str | None, str, str]:
    """
    Finds the file for a spoken description.
    Returns (path, status, label). status is 'ok', 'missing' or 'cancelled'.
    Handles 'latest download' and asks 'which one?' when several files match equally well.
    loose=True also tries each spoken word on its own and asks before using the result.
    """
    keyword, extensions = parse_spoken_file_query(file_text)
    words = keyword.split()

    if any(w in _LATEST_WORDS for w in words):
        words = [w for w in words if w not in _LATEST_WORDS and w not in _DOWNLOAD_WORDS]
        if not words:
            path = find_latest_file(extensions=extensions, downloads_only=True) or find_latest_file(
                extensions=extensions
            )
            return (path, "ok", "") if path else (None, "missing", "recent file")

    search_keyword = " ".join(words).strip()
    if not search_keyword:
        return None, "missing", file_text

    matches, is_loose = _search_with_fallbacks(search_keyword, extensions, loose)
    if not matches:
        return None, "missing", search_keyword

    if is_loose:
        name = os.path.basename(matches[0][1])
        reply = get_valid_input(f"I couldn't find an exact match, but I found {name}. Should I use it?")
        if is_affirmative(reply):
            return matches[0][1], "ok", search_keyword
        return None, "missing", search_keyword

    # One clear winner: use it without asking
    if len(matches) == 1 or matches[0][0] - matches[1][0] >= 10:
        return matches[0][1], "ok", search_keyword

    ordinal = ["first", "second", "third"]
    options = ". ".join(
        f"{ordinal[i]}, {os.path.basename(path)}" for i, (_, path) in enumerate(matches)
    )
    reply = get_valid_input(f"I found {len(matches)} similar files. {options}. Which one do you mean?")
    choice = _parse_choice(reply, len(matches))
    if choice is None:
        speak("I didn't get a clear choice. Cancelling operation.")
        return None, "cancelled", search_keyword
    return matches[choice][1], "ok", search_keyword


def _resolve_file(file_text: str, retries: int = 2) -> str | None:
    """
    FIX: stays inside the file flow when nothing is found.
    Asks for the file name again (up to `retries` times) instead of dropping to Gemini.
    """
    attempt = 0
    while True:
        path, status, label = _pick_file(file_text, loose=True)
        if status == "ok":
            return path
        if status == "cancelled":
            return None
        if attempt >= retries:
            speak(f"I still couldn't find {label}. Cancelling operation.")
            return None

        attempt += 1
        reply = get_valid_input(
            f"I couldn't find any file matching {label}. "
            "Please say the file name again, or say cancel.",
            max_retries=2,
        )
        if not reply or is_cancel_reply(reply):
            speak("Okay, Sir. Cancelling operation.")
            return None

        # The reply may be a full sentence like "send cover letter pdf"
        cleaned, _ = _split_file_and_recipient(reply)
        file_text = cleaned or reply
        speak("Searching your files...")


def _shorten(text: str, limit: int = 400) -> str:
    """Cuts long text at the last full sentence within the limit."""
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    cut = max(text.rfind(".", 0, limit), text.rfind("!", 0, limit), text.rfind("?", 0, limit))
    return text[: cut + 1] if cut > 40 else text[:limit].rstrip() + "..."


def handle_summarize_document(query: str) -> None:
    """'Summarize research article' -> finds the file, reads it, speaks a summary."""
    q = re.sub(r"^(?:jarvis\s+)?sunrise\s+", " ", query.lower())  # STT often hears "summarise" as "sunrise"
    q = re.sub(
        r"\b(please|jarvis|can you|could you|give me|tell me|summarize|summarise|summary|of|about|for me|read)\b",
        " ",
        q,
    )
    file_text = re.sub(r"\s+", " ", q).strip()

    keyword, _ = parse_spoken_file_query(file_text)
    if not keyword:
        file_text = get_valid_input("Which document should I summarize?")
        if not file_text:
            speak("No file name provided. Cancelling operation.")
            return

    speak("Searching your files...")
    path, status, _ = _pick_file(file_text)
    if status == "cancelled":
        return
    if status == "missing":
        if _FILE_WORD_RE.search(query.lower()):
            speak("I couldn't find a file matching that. Please check the file name and try again.")
        else:
            # Not a file request after all (e.g. "summarize the history of Pakistan")
            speak(ask_gemini(query))
        return

    name = os.path.basename(path)
    speak(f"Reading {name}. One moment.")
    text = extract_document_text(path, max_chars=8000)
    if not text:
        speak(
            "I couldn't read any text from that file. It may be a scanned document, "
            "or the pypdf and python-docx packages may be missing."
        )
        return

    summary = _ask_gemini_raw(
        "Summarize the following document in three short sentences for a spoken reply. "
        "Do not use bullet points. Write it in your own words and never copy phrases word for word, "
        "because the text was extracted from a file and may contain missing spaces or joined words.\n\n"
        f"Document name: {name}\n\n{text}"
    )
    speak(summary)
    if summary.startswith("Gemini is unavailable:"):
        return

    if is_affirmative(get_valid_input("Would you like me to email this summary to yourself?", spoken_confirmation=True)):
        speak(send_email("myself", f"Summary of {name}", summary))
    else:
        speak("Okay, Sir.")  # FIX: JARVIS used to stay silent after "no"


def handle_clipboard_command(query: str) -> None:
    """Summarizes, reads, or translates whatever is on the clipboard."""
    q = query.lower()
    text = get_clipboard_text()
    if not text:
        speak("Your clipboard is empty, Sir.")
        return

    if "translate" in q:
        match = re.search(r"\b(?:to|into)\s+([a-z]+)\s*$", q) or re.search(r"\b(?:to|into)\s+([a-z]+)\b", q)
        language = match.group(1) if match else "English"
        prompt = f"Translate the following text to {language}. Reply with only the translation.\n\n{text[:4000]}"
    elif re.search(r"\b(read|speak)\b", q):
        speak(text[:500])
        return
    else:
        prompt = f"Summarize the following text in two short sentences:\n\n{text[:6000]}"

    speak(_ask_gemini_raw(prompt))


def handle_morning_briefing() -> None:
    """Date, weather, battery, to-do count, reminders and unread emails in one go."""
    now = datetime.datetime.now()
    speak(
        f"Here is your briefing, {USER_NAME}. Today is {now.strftime('%A, %B %d')}, "
        f"and the time is {now.strftime('%I:%M %p').lstrip('0')}."
    )

    try:
        city = get_current_location().get("city", "Islamabad")
        speak(get_weather_info(f"weather in {city}"))
    except Exception as e:
        print(f"[Briefing Warning]: Weather unavailable: {e}")

    try:
        if prayer.get_settings()["enabled"]:
            speak(prayer.next_prayer_text())
    except Exception as e:
        print(f"[Briefing Warning]: Prayer times unavailable: {e}")

    try:
        battery = psutil.sensors_battery()
        if battery:
            state = "plugged in" if battery.power_plugged else "not plugged in"
            speak(f"Your battery is at {battery.percent} percent and {state}.")
    except Exception as e:
        print(f"[Briefing Warning]: Battery unavailable: {e}")

    try:
        tasks = todo_items("to do")
        if tasks:
            task_word = "item" if len(tasks) == 1 else "items"
            speak(f"You have {len(tasks)} {task_word} on your to do list.")
        pending = get_pending_reminders()
        if pending:
            reminder_word = "reminder" if len(pending) == 1 else "reminders"
            speak(f"You have {len(pending)} pending {reminder_word}.")
    except Exception as e:
        print(f"[Briefing Warning]: Lists unavailable: {e}")

    try:
        speak("Checking your inbox...")
        speak(_shorten(read_unread_emails(), 400))
    except Exception as e:
        print(f"[Briefing Warning]: Email unavailable: {e}")


# ----------------------------- reminder alerts -----------------------------

_watcher_started = False


def start_reminder_watcher(speak_fn=None, log_fn=None, interval: int = 5) -> None:
    """
    Background thread that speaks reminders when they become due.
    Reminders are stored on disk, so they survive restarts (missed ones are spoken at startup).
    """
    global _watcher_started
    if _watcher_started:
        return
    _watcher_started = True
    speaker = speak_fn or speak

    def _loop() -> None:
        while True:
            time.sleep(interval)
            try:
                for message in get_due_reminders():
                    print(f"[JARVIS Reminder]: {message}")
                    if log_fn:
                        log_fn(f"[REMINDER]: {message}")
                    for _ in range(3):  # retry if the voice engine is busy
                        try:
                            speaker(f"Sir, this is your reminder: {message}.")
                            break
                        except Exception as e:
                            print(f"[Reminder Speak Warning]: {e}")
                            time.sleep(3)
            except Exception as e:
                print(f"[Reminder Watcher Error]: {e}")

    threading.Thread(target=_loop, daemon=True, name="reminder-watcher").start()

    # Scheduled messages + proactive alerts (gui.py gets this automatically,
    # because it already calls start_reminder_watcher).
    start_proactive_watcher(
        speaker,
        log_fn,
        send_whatsapp=send_whatsapp_message,
        send_email=send_email,
        read_unread=read_unread_emails,
    )


# ----------------------------- scheduled messages -----------------------------

def handle_schedule_message(query: str) -> None:
    """'Send WhatsApp to Ali at 5 pm saying happy birthday' -> stored, sent later by the watcher."""
    info = parse_scheduled_message(query)

    channel = info["channel"]
    if not channel:
        reply = (get_valid_input("Should I send it on WhatsApp or email?") or "").lower()
        if re.search(r"whats ?app|message|text", reply):
            channel = "whatsapp"
        elif re.search(r"e-?mail|mail", reply):
            channel = "email"
        else:
            speak("I didn't get a channel. Cancelling operation.")
            return

    recipient = info["recipient"]
    if not recipient:
        recipient = _clean_recipient(get_valid_input("Who is the recipient?") or "")
    if not recipient:
        speak("No recipient specified. Cancelling operation.")
        return

    # Check the contact exists NOW, so it does not fail silently later
    if channel == "whatsapp":
        found = resolve_whatsapp_phone(recipient)
    else:
        found = _resolve_document_recipient(recipient)
    if not found:
        speak(f"I couldn't find {recipient} in your contacts. Please add them and try again.")
        return

    body = info["body"] or get_valid_input("What should the message say?")
    if not body:
        speak("No message captured. Cancelling operation.")
        return

    due = info["due"]
    if not due:
        reply = get_valid_input("When should I send it? For example, in 10 minutes, or at 5 pm.")
        parsed = parse_reminder((reply or "").lower())
        due = parsed[0] if parsed else None
    if not due:
        speak("I couldn't understand the time. Cancelling operation.")
        return
    if due <= datetime.datetime.now():
        speak("That time has already passed. Cancelling operation.")
        return

    label = "WhatsApp message" if channel == "whatsapp" else "email"
    confirmation = get_valid_input(
        f"I will send this {label} to {recipient} at {describe_due(due)}, saying: {body}. "
        "Should I schedule it?", spoken_confirmation=True
    )
    if not is_affirmative(confirmation):
        speak("Okay, Sir. Not scheduled.")
        return

    add_scheduled(channel, recipient, body, due)
    extra = " Keep JARVIS running and WhatsApp Web logged in." if channel == "whatsapp" else " Keep JARVIS running."
    speak(f"Scheduled for {describe_due(due)}.{extra}")


# ----------------------------- read and reply to emails -----------------------------

_EMAIL_ORD_STRONG = [("first", "1st", "latest", "newest"), ("second", "2nd"), ("third", "3rd"),
                     ("fourth", "4th"), ("fifth", "5th")]
_EMAIL_ORD_WEAK = [("one", "1"), ("two", "2"), ("three", "3"), ("four", "4"), ("five", "5")]
_EMAIL_ORD_NAMES = ["First", "Second", "Third", "Fourth", "Fifth"]
_DONE_RE = re.compile(r"\b(done|nothing|that'?s all|that is all|exit|no thanks|never mind|nevermind|cancel|stop|no)\b")
_CHANGE_RE = re.compile(r"\b(change|edit|redo|rewrite|again|different|modify|shorter|longer)\b")


def _email_index(text: str | None, count: int) -> int | None:
    """'the second one' -> 1. Strong words are checked first so 'second one' is not read as 'one'."""
    t = (text or "").lower()
    tables = (_EMAIL_ORD_STRONG, _EMAIL_ORD_WEAK) if len(t.split()) <= 4 else (_EMAIL_ORD_STRONG,)
    for table in tables:
        for index, words in enumerate(table[:count]):
            if any(re.search(rf"\b{re.escape(w)}\b", t) for w in words):
                return index
    return None


def _sender_label(em: dict) -> str:
    """Name to speak. If the sender has no display name, say the company ('meezanbank'), not the address."""
    name = em.get("from_name") or em.get("from_addr") or "unknown sender"
    if "@" in name:
        domain = name.split("@")[-1]
        name = domain.split(".")[0] or domain
    return name


def _email_line(index: int, em: dict) -> str:
    subject = em["subject"]
    if len(subject) > 90:
        subject = subject[:90].rsplit(" ", 1)[0] + "..."
    return f"{_EMAIL_ORD_NAMES[index]}, from {_sender_label(em)}: {subject}."


def _speak_email_summary(em: dict) -> None:
    body = em.get("body", "")
    if not body:
        speak("This email has no readable text.")
        return
    summary = (_ask_gemini_raw(
        "Summarize this email in two short sentences for a spoken reply. "
        "Say what the sender wants. Do not use bullet points.\n\n"
        f"From: {_sender_label(em)}\nSubject: {em['subject']}\n\n{body[:3000]}"
    ) or "").strip()
    speak(summary if len(summary) > 10 else _shorten(body, 400))


def _draft_email_reply(em: dict, instruction: str, previous_draft: str = "") -> str:
    """Gemini writes the reply body. Falls back to a plain version if Gemini returns nothing."""
    prompt = (
        "Write a short, polite email reply of under 80 words. Output ONLY the reply text: "
        "no subject line, no placeholders such as [Name], no markdown. "
        "Express the point naturally in your own words; never copy the instruction word for word. "
        f"Start with a greeting to {_sender_label(em)} and end with a sign-off "
        f"from {USER_NAME}.\n\n"
    )
    if previous_draft:
        prompt += f"Previous draft:\n{previous_draft}\n\nChange it like this: {instruction}\n\n"
    else:
        prompt += f"The reply must say: {instruction}\n\n"
    prompt += f"Original email from {_sender_label(em)}, subject '{em['subject']}':\n{em.get('body', '')[:1500]}"

    draft = (_ask_gemini_raw(prompt) or "").strip()
    draft = re.sub(r"(?im)^subject:.*\n?", "", draft).replace("**", "").strip()
    if len(draft) < 10 or draft.startswith("Gemini is unavailable:"):
        name = em["from_name"] or "there"
        draft = f"Hello {name},\n\n{instruction}\n\nRegards,\n{USER_NAME}"
    return draft


def _reply_to_email(em: dict) -> bool:
    """
    Dictate the main point, review the AI draft, then send it as a proper threaded reply.
    Returns True when the reply is finished (sent or cancelled) and False when it was refused
    (no-reply address), so the caller can stay in the inbox conversation.
    """
    to_addr = em["reply_to"] or em["from_addr"]
    name = _sender_label(em)
    if not to_addr or is_noreply_address(to_addr):
        speak(f"That email came from a no-reply address, so I can't reply to {name}.")
        return False

    instruction = get_valid_input("What should the reply say? Tell me the main point and I will write it properly.")
    if not instruction:
        speak("No reply captured. Cancelling operation.")
        return True

    draft = _draft_email_reply(em, instruction)
    for attempt in range(3):
        speak(f"Here is the draft reply to {name}: {draft}")
        answer = get_valid_input("Should I send it? Say yes, change, or cancel.", spoken_confirmation=True)
        if is_affirmative(answer):
            speak("Sending your reply...")
            ok, message = send_reply(to_addr, em["subject"], draft, em["message_id"], em["references"])
            if ok:
                mark_email(em["uid"], read=True, answered=True)
                speak(f"Reply sent to {name}.")
            else:
                speak(message)
            return True
        if attempt < 2 and _CHANGE_RE.search((answer or "").lower()):
            change = get_valid_input("What should I change?")
            if not change:
                break
            draft = _draft_email_reply(em, change, previous_draft=draft)
            continue
        break
    speak("Reply cancelled.")
    return True


def handle_inbox_flow(query: str) -> None:
    """
    'Check my email' / 'any email from Zeeshan' / 'reply to the second email'.
    Lists the newest emails, then lets you read, reply to, or mark them as read by voice.
    Reading never marks an email as read by itself.
    """
    q = query.lower()
    reply_intent = bool(re.search(r"\b(reply|respond|answer)\b", q))
    mark_intent = bool(re.search(r"\bmark\b", q))

    sender_term = sender_label = None
    m = re.search(r"\bfrom\s+([a-z0-9@._ ]+?)(?:\s+(?:and|please|today|yesterday|now)\b|$)", q)
    name = m.group(1).strip() if m else ""
    if not name and re.search(r"\bfrom\s*$", q):
        # speech recognition cut the sentence off after "from"
        name = (get_valid_input("Whose emails should I look for?", max_retries=2) or "").lower().strip()
        if not name:
            speak("Okay, Sir.")
            return
    if name and name not in {"me", "myself"}:
        sender_label = name
        contact = getattr(config, "CONTACTS", {}).get(name)
        sender_term = contact.get("email") if isinstance(contact, dict) and contact.get("email") else name

    speak("Checking your inbox...")
    try:
        emails, total = fetch_emails(limit=3, unread_only=not sender_term, sender=sender_term)
    except Exception as e:
        print(f"[Inbox Error]: {e}")
        speak(str(e) if isinstance(e, RuntimeError) else
              "I couldn't reach your inbox. Please check your internet connection and email credentials.")
        return

    if not emails:
        speak(f"I found no emails from {sender_label}." if sender_label else "You have no unread emails, Sir.")
        return

    selected, pending = None, None
    idx = _email_index(q, len(emails))
    if idx is not None:
        selected, pending = idx, ("reply" if reply_intent else ("mark" if mark_intent else "read"))
    elif reply_intent and sender_term:
        selected, pending = 0, "reply"
    else:
        if sender_label:
            intro = f"Here are the latest {len(emails)} emails from {sender_label}."
        else:
            plural = "" if total == 1 else "s"
            intro = f"You have {total} unread email{plural}. Here are the latest {len(emails)}."
        speak(intro + " " + " ".join(_email_line(i, em) for i, em in enumerate(emails)))
        if mark_intent:
            pending = "mark"   # then it asks "Which email do you mean?"

    misses = 0
    for _ in range(8):  # safety limit so the loop can never run forever
        if pending is None:
            prompt = (
                "What would you like to do? Say read the first one, reply to the second one, or done."
                if selected is None
                else "Say reply, mark as read, read another, or done."
            )
            answer = get_valid_input(prompt, max_retries=2)
            if not answer:
                speak("Okay, Sir.")
                return
            a = answer.lower()
            new_idx = _email_index(a, len(emails))
            wants_reply = bool(re.search(r"\b(reply|respond|answer)\b", a))
            wants_mark = bool(re.search(r"\bmark\b", a))
            wants_more = bool(re.search(r"\b(another|next|other|list)\b", a))
            wants_read = bool(re.search(r"\b(read|open|tell|what|summari[sz]e)\b", a)) or new_idx is not None
            # A real command wins over "done": people often repeat the options,
            # e.g. "reply to the second one or done".
            if _DONE_RE.search(a) and not (wants_reply or wants_mark or wants_more or wants_read):
                speak("Okay, Sir.")
                return
            if new_idx is not None:
                selected = new_idx
            if wants_reply:
                pending = "reply"
            elif wants_mark:
                pending = "mark"
            elif wants_more:
                selected = None
                speak(" ".join(_email_line(i, em) for i, em in enumerate(emails)))
                continue
            elif wants_read:
                pending = "read"
            else:
                misses += 1
                if misses >= 2:
                    speak("Okay, Sir.")
                    return
                speak("Sorry, I didn't understand that.")
                continue

        if selected is None:
            if len(emails) == 1:
                selected = 0
            else:
                which = get_valid_input("Which email do you mean? Say first, second or third.", max_retries=2)
                selected = _email_index(which, len(emails))
                if selected is None:
                    pending = None
                    continue

        em, action, pending = emails[selected], pending, None
        if action == "read":
            speak(f"{_EMAIL_ORD_NAMES[selected]} email, from {_sender_label(em)}.")
            _speak_email_summary(em)
        elif action == "mark":
            speak("Marked as read." if mark_email(em["uid"], read=True) else "I couldn't mark it as read.")
        elif action == "reply":
            if _reply_to_email(em):
                return
            # refused (no-reply address): stay here so "read another" or "done" still works
    speak("Okay, Sir.")


# ----------------------------- contacts by voice -----------------------------

_CONTACT_RE = re.compile(
    r"\b(?:add|save|create|new|make)\b.*\bcontact\b"
    r"|\b(?:remove|delete)\b.*\bcontact\b"
    r"|\b(?:list|show|read|tell me)\b.*\bcontacts\b"
    r"|\bmy contacts\b"
)
_NUMBER_TOKENS = set(contacts.DIGIT_WORDS) | {
    "double", "triple", "plus", "number", "phone", "mobile", "cell", "no", "with", "email", "mail", "is",
}
_SKIP_REPLY_RE = re.compile(r"\b(skip|no|none|nope|not now|cancel|nothing)\b")


def _split_contact_phrase(rest: str) -> tuple[str, str]:
    """'zohaib number 0300 1234567' -> ('zohaib', 'number 0300 1234567')."""
    tokens = rest.split()
    for i, token in enumerate(tokens):
        if token in _NUMBER_TOKENS or re.match(r"^\+?\d", token):
            return " ".join(tokens[:i]), " ".join(tokens[i:])
    return " ".join(tokens), ""


def _speak_number(phone: str) -> str:
    return "plus " + " ".join(phone.lstrip("+"))


def _add_contact_flow(q: str) -> None:
    m = re.search(r"\bcontacts?\b\s*(.*)$", q)
    rest = re.sub(r"^(?:named|called|name|for)\s+", "", m.group(1).strip()) if m else ""
    name_part, number_part = _split_contact_phrase(rest)

    email, mentioned_email = None, False
    em = re.search(r"\be-?mail\s+(?:is\s+|address\s+)?(.+)$", number_part)
    if em:
        mentioned_email = True
        email = contacts.spoken_to_email(em.group(1))
        number_part = number_part[: em.start()]

    name = contacts.clean_name(name_part)
    if not name:
        name = contacts.clean_name(get_valid_input("What is the contact's name?") or "")
    if not name:
        speak("No name captured. Cancelling operation.")
        return
    if contacts.is_builtin(name):
        speak(f"{name} is saved in your config file, so I can't change it by voice.")
        return

    phone = contacts.normalize_phone(contacts.spoken_to_digits(number_part))
    if not phone:
        reply = get_valid_input(f"What is {name}'s phone number? Say the digits one by one.")
        phone = contacts.normalize_phone(contacts.spoken_to_digits(reply or ""))
    if not phone:
        speak("I couldn't understand a valid phone number. Cancelling operation.")
        return

    if not mentioned_email:
        reply = (get_valid_input("Do you want to add an email address? Say the address, or say skip.", max_retries=1) or "").lower()
        if reply and not _SKIP_REPLY_RE.search(reply):
            email = contacts.spoken_to_email(reply)
            if not email:
                speak("I couldn't understand that email address, so I will save the contact without it.")

    verb = "update" if name in config.CONTACTS else "save"
    answer = get_valid_input(f"I will {verb} {name} with number {_speak_number(phone)}. Should I proceed?")
    if not is_affirmative(answer):
        speak("Okay, Sir. Contact not saved.")
        return

    contacts.add_contact(name, phone, email)
    extra = " The email address was saved too." if email else f" You can now say send message to {name}."
    speak(f"Saved {name}." + extra)


def _remove_contact_flow(q: str) -> None:
    m = re.search(r"\bcontacts?\b\s*(.*)$", q)
    name = contacts.clean_name(m.group(1) if m else "")
    if not name:
        name = contacts.clean_name(get_valid_input("Which contact should I remove?") or "")
    if not name:
        speak("No name captured. Cancelling operation.")
        return
    if name not in config.CONTACTS:
        speak(f"I couldn't find a contact named {name}.")
        return
    if contacts.is_builtin(name):
        speak(f"{name} is saved in your config file, so I can't remove it by voice.")
        return
    if not is_affirmative(get_valid_input(f"Should I remove {name} from your contacts?", spoken_confirmation=True)):
        speak("Okay, Sir. Contact kept.")
        return
    result = contacts.remove_contact(name)
    speak(f"Removed {name}." if result == "removed" else f"I couldn't remove {name}.")


def handle_contact_command(query: str) -> None:
    """'add contact Zohaib number 0300...', 'remove contact Zohaib', 'show my contacts'."""
    q = query.lower().strip()
    if re.search(r"\b(?:remove|delete)\b", q):
        _remove_contact_flow(q)
    elif re.search(r"\b(?:add|save|create|new|make)\b", q):
        _add_contact_flow(q)
    else:
        names = contacts.all_names()
        if not names:
            speak("You have no contacts saved.")
            return
        more = " and more" if len(names) > 10 else ""
        speak(f"You have {len(names)} contacts: " + ", ".join(names[:10]) + more + ".")


# ----------------------------- inbox cleanup (mark as read, never delete) -----------------------------

_CLEANUP_RE = re.compile(
    r"\b(?:mark|set)\b.*\b(?:all|every|everything)\b.*\bread\b"
    r"|\b(?:clean|clear|tidy|empty)\b.*\b(?:inbox|unread)\b"
)
_CLEANUP_NOISE_RE = re.compile(
    r"\b(?:please|jarvis|my|the|all|every|everything|unread|new|old|emails?|e-?mails?|mails?|messages?|inbox|"
    r"as|read|mark|set|clean|clear|tidy|empty|from|up|of|in|to)\b"
)


def _cleanup_sender(q: str) -> str:
    """'mark all emails from linkedin as read' -> 'linkedin'.  'clean my inbox' -> '' (everything unread)."""
    sender = re.sub(r"\s+", " ", _CLEANUP_NOISE_RE.sub(" ", normalize_command(q))).strip(" .?!\"“”")
    if re.fullmatch(r"linkedin(?:\s+jobs?)?(?:\s+alerts?)?", sender):
        return "linkedin"
    return sender


def handle_inbox_cleanup(query: str) -> None:
    """Marks many unread emails as read at once. Asks first, and only changes the read flag."""
    sender = _cleanup_sender(query)
    label = sender or "everyone"
    term = sender
    contact = getattr(config, "CONTACTS", {}).get(sender)
    if isinstance(contact, dict) and contact.get("email"):
        term = contact["email"]

    speak("Checking your inbox...")
    try:
        total = count_unread(term or None)
    except Exception as e:
        print(f"[Cleanup Error]: {e}")
        speak(str(e) if isinstance(e, RuntimeError) else
              "I couldn't reach your inbox. Please check your internet connection and email credentials.")
        return

    if not total:
        speak(f"You have no unread emails from {sender}." if sender else "You have no unread emails, Sir.")
        return

    scope = f"from {label}" if sender else "in total"
    question = (
        f"You have {total:,} unread emails {scope}. Should I mark all of them as read? "
        "I never delete anything, I only change them to read."
    )
    if not is_affirmative(get_valid_input(question)):
        speak("Okay, Sir. Nothing was changed.")
        return

    speak("Working on it. This can take a minute for a large inbox.")
    try:
        done = mark_all_read(term or None)
    except Exception as e:
        print(f"[Cleanup Error]: {e}")
        speak("Something went wrong while marking the emails. Some of them may already be marked.")
        return
    speak(f"Done. I marked {done:,} emails as read.")


# ----------------------------- screen assistant -----------------------------

_SCREEN_RE = re.compile(
    r"\bwhat(?:'s|s| is)?\b.*\bon\s+(?:my\s+|the\s+)?screen\b"
    r"|\b(?:look at|see|read|describe|explain|check|analy[sz]e)\b.*\b(?:my\s+|the\s+|this\s+)?screen\b"
    r"|\b(?:explain|fix|solve|debug)\b.*\b(?:error|exception|bug|traceback)\b"
    r"|\bwhat does this (?:error|screen|page|message) (?:say|mean)\b"
)


def handle_screen_command(query: str) -> None:
    """Takes a screenshot (not saved), sends it to Gemini with your question, speaks the answer."""
    speak("Looking at your screen.")
    image = capture_screen_jpeg()
    if not image:
        speak("I couldn't capture the screen.")
        return
    prompt = (
        "The attached image is a screenshot of the user's screen. "
        f"The user said: '{query}'. Answer using what is visible. If the screen shows an error, "
        "explain what it means and the most likely fix. Do not read out passwords or private numbers."
    )
    answer = (ask_gemini_with_image(prompt, image) or "").strip()
    speak(_shorten(answer, 600) if answer else "I couldn't make sense of the screen.")


# ----------------------------- command router -----------------------------

_CLIPBOARD_RE = re.compile(r"\bclipboard\b|\bwhat i (?:have )?copied\b|\bcopied text\b")
_SUMMARIZE_RE = re.compile(r"\b(summarize|summarise|summary)\b")
# FIX: speech recognition often hears "summarise <file>" as "sunrise <file>".
# "sunrise time" / "sunrise today" are left alone so weather questions still work.
_SUNRISE_RE = re.compile(r"^(?:jarvis\s+)?sunrise\s+(?!time\b|today\b|tomorrow\b|at\b|in\b|is\b)\w+")
_BRIEFING_RE = re.compile(r"\b(good morning|morning (?:breakfast )?briefing|daily briefing|brief me|my briefing)\b")


_INBOX_RE = re.compile(
    r"\b(?:check|read|open|show|any|summari[sz]e)\b.*\b(?:e-?mails?|mail|inbox)\b"
    r"|\b(?:unread|new)\s+(?:e-?mails?|mails?)\b"
    r"|\b(?:reply|respond)\b.*\b(?:e-?mails?|mail)\b"
    r"|\b(?:e-?mails?|mail)\s+from\b"
    r"|\bmark\b.*\bread\b"
    r"|\binbox\b"
)
_COMPOSE_VERB_RE = re.compile(r"\b(send|write|compose|draft)\b")
_NOT_INBOX_RE = re.compile(r"\b(remind me|alarm|schedule|scheduled|alerts?)\b")


def is_inbox_command(query_lower: str) -> bool:
    """Reading / replying to emails. 'send an email' and reminders are NOT inbox commands."""
    q = query_lower
    return bool(_INBOX_RE.search(q) and not _COMPOSE_VERB_RE.search(q) and not _NOT_INBOX_RE.search(q))


def _extra_route(query_lower: str) -> str | None:
    if re.search(r"\b(?:delete|delet|erase|remove)\b.*\b(?:emails?|inbox)\b", query_lower) or re.fullmatch(r"(?:delete|remove) (?:the )?(?:previous|last)(?: one)?", query_lower.strip()):
        return "email_delete"
    if re.fullmatch(r"(?:perform|do)(?: an?| some)? (?:addition|subtraction|multiplication|division|calculation)", query_lower):
        return "arithmetic"
    # These four come first: "alerts" or "mark ... read" inside them must not reach the older routes.
    if is_list_removal(query_lower):
        return "list_removal"
    if _CLEANUP_RE.search(query_lower):
        return "cleanup"
    if _CONTACT_RE.search(query_lower):
        return "contact"
    if prayer.is_prayer_command(query_lower):
        return "prayer"
    if _SCREEN_RE.search(query_lower):
        return "screen"
    if is_schedule_command(query_lower):
        return "schedule"
    if is_proactive_command(query_lower):
        return "proactive"
    if is_document_command(query_lower):
        return "document"
    if is_inbox_command(query_lower):
        return "inbox"
    if _CLIPBOARD_RE.search(query_lower):
        return "clipboard"
    if _SUMMARIZE_RE.search(query_lower) or _SUNRISE_RE.match(query_lower):
        return "summarize"
    if _BRIEFING_RE.search(query_lower):
        return "briefing"
    return None


def is_extra_command(query_lower: str) -> bool:
    """True if this command is handled by a multi-step flow in main.py."""
    return _extra_route(query_lower) is not None


@interruptible_task
def handle_extra_commands(query: str) -> bool:
    """Runs the matching multi-step flow. Returns True if the command was handled."""
    route = _extra_route(query.lower())
    if route == "email_delete":
        speak("Email deletion is not supported. To clear unread flags, say clean my inbox. No emails were deleted.")
    elif route == "list_removal":
        if is_affirmative(get_valid_input(f"Confirm this list change: {query}. Say yes or no.", spoken_confirmation=True)):
            speak(remove_from_list(query, confirmed=True) or process_todo_command(query, confirmed=True)
                  or "I couldn't find a matching list change.")
        else:
            speak("Nothing was removed.")
    elif route == "arithmetic":
        expression = get_valid_input("What should I calculate? For example, 5 plus 3.")
        if expression:
            try:
                speak(calculate(expression))
            except (ValueError, SyntaxError, ZeroDivisionError, OverflowError):
                speak("I couldn't calculate that. Try calculate 5 plus 3. Division by zero is not supported.")
    elif route == "cleanup":
        handle_inbox_cleanup(query)
    elif route == "contact":
        handle_contact_command(query)
    elif route == "prayer":
        speak(prayer.process_prayer_command(query.lower()) or "Sorry, I didn't understand that prayer command.")
    elif route == "screen":
        handle_screen_command(query)
    elif route == "schedule":
        handle_schedule_message(query)
    elif route == "proactive":
        speak(process_proactive_command(query.lower()) or "Sorry, I didn't understand that alert command.")
    elif route == "inbox":
        handle_inbox_flow(query)
    elif route == "document":
        handle_document_command(query)
    elif route == "clipboard":
        handle_clipboard_command(query)
    elif route == "summarize":
        handle_summarize_document(query)
    elif route == "briefing":
        handle_morning_briefing()
    else:
        return False
    return True


# =====================================================================
# EXISTING FLOWS
# =====================================================================

@interruptible_task
def handle_email_flow(initial_query: str = "") -> None:
    recipient_input = None

    if " to " in initial_query:
        extracted = initial_query.split(" to ")[-1].strip()
        # Clean trailing phrasing
        extracted = extracted.replace("saying", "").replace("that", "").strip()
        if extracted:
            recipient_input = extracted

    if not recipient_input:
        recipient_input = get_valid_input("Who is the recipient?")

    if not recipient_input:
        speak("No recipient provided. Cancelling email operation.")
        return

    # Verify recipient exists or can be resolved
    resolved_addr = resolve_recipient(recipient_input)
    if not resolved_addr or "@" not in resolved_addr:
        speak(
            f"Sorry, I couldn't resolve {recipient_input} to a valid email address."
        )
        return

    subject = get_valid_input("What is the subject of the email?")
    if not subject:
        subject = "Voice Message from JARVIS"

    body = get_valid_input("What message should I include in the body?")
    if not body:
        speak("No message content captured. Cancelling email operation.")
        return

    confirmation = get_valid_input(
        f"I am ready to send an email to {recipient_input} with subject {subject}. Should I send it now?", spoken_confirmation=True
    )

    if is_affirmative(confirmation):
        speak("Sending email now...")
        # send_email returns a string message
        result_msg = send_email(recipient_input, subject, body)
        speak(result_msg)
    else:
        speak("Email task cancelled.")


@interruptible_task
def handle_ai_whatsapp_flow(query: str = "") -> None:
    """Handles drafting and sending WhatsApp messages with AI assistance."""
    target = None

    if " to " in query.lower():
        extracted = query.lower().split(" to ")[-1].strip()
        clean_phrases = [
            " through whatsapp",
            " via whatsapp",
            " on whatsapp",
            " by whatsapp",
            " and say",
            " saying",
            " that"
        ]
        for phrase in clean_phrases:
            extracted = extracted.replace(phrase, "").strip()
        if extracted:
            target = extracted

    # Clean leading verbs/phrases if target was extracted along with command prefixes
    if target:
        for prefix in ["send message to ", "send a message to ", "message to ", "send it to ", "send to "]:
            if target.startswith(prefix):
                target = target.replace(prefix, "").strip()

    if target and target.strip() in {"whatsapp", "whats app", "a message", "message", "a whatsapp message", "whatsapp message"}:
        target = None

    if not target:
        target = get_valid_input("Who would you like to send a WhatsApp message to?")

    # Ensure target prompted directly from user is also cleaned
    if target:
        for prefix in ["send message to ", "send a message to ", "message to ", "send it to ", "send to "]:
            if target.lower().startswith(prefix):
                target = target.lower().replace(prefix, "").strip()

    if not target:
        speak("No recipient specified. Cancelling operation.")
        return

    if not resolve_whatsapp_phone(target):
        speak(f"I couldn't find a WhatsApp number for {target}. Please add them to your contacts list and try again.")
        return

    topic = get_valid_input("What is the message about?")
    if not topic:
        speak("No topic provided. Cancelling operation.")
        return

    # FIX: "send research article" as a topic means a FILE, not a text message
    # (the old flow sent "Please find attached..." with nothing attached).
    if is_document_command(topic.lower()):
        speak("That sounds like a file, so I will switch to file sending.")
        handle_document_whatsapp_flow(initial_query=f"{topic} to {target}")
        return

    speak("Drafting message using Gemini AI...")
    draft = generate_draft(topic)
    if draft.startswith("Gemini is unavailable:"):
        speak("AI drafting is unavailable. I can use your exact message instead.")
        draft = topic

    for attempt in range(3):
        speak(f"Here is the draft: {draft}")
        confirm = get_valid_input("Should I send this message now? Say yes, change, or cancel.", spoken_confirmation=True)

        if is_affirmative(confirm):
            speak("Delivering WhatsApp message...")
            if send_whatsapp_message(target, draft):
                speak("WhatsApp message sent successfully!")
            else:
                speak("Failed to send WhatsApp message. Please check recipient contact details.")
            return

        if attempt < 2 and _CHANGE_RE.search((confirm or "").lower()):
            change = confirm
            if len((confirm or "").split()) <= 2:   # just "change" with no detail
                change = get_valid_input("What should I change?")
                if not change:
                    break
            revised = generate_draft(f"{topic}. Previous draft: {draft}. Apply this change: {change}")
            if revised.startswith("Gemini is unavailable:"):
                speak("AI drafting is unavailable. Message cancelled. Nothing was sent.")
                return
            draft = revised
            continue
        break

    speak("Message cancelled.")


def main() -> None:
    greet_user()
    start_reminder_watcher()

    while True:
        query = listen_for_command()

        if query == "none" or not query:
            continue

        query = normalize_command(query)
        query_lower = query.lower()

        # 1. Immediate Exit Commands (whole words only)
        if is_exit_command(query_lower):
            speak("Shutting down voice systems. Goodbye!")
            sys.exit()

        # 2. Multi-step skills: send file, summarize, clipboard, briefing
        #    (must come BEFORE the email/WhatsApp message routes)
        if is_extra_command(query_lower):
            handle_extra_commands(query)
            continue

        # 3. Email Sending Route
        if any(
            cmd in query_lower
            for cmd in [
                "send email",
                "send an email",
                "email send",
                "mail someone",
                "write email",
                "service send email",
            ]
        ):
            handle_email_flow(initial_query=query)
            continue

        # 4. Email Reading Route (IMAP Integration)
        if any(
            cmd in query_lower
            for cmd in [
                "check email",
                "read email",
                "check my inbox",
                "unread emails",
                "any new emails",
            ]
        ):
            speak("Checking your inbox...")
            summary = read_unread_emails()
            speak(summary)
            continue

        # 5. WhatsApp AI Drafting Route
        if any(
            cmd in query_lower
            for cmd in [
                "send whatsapp",
                "whatsapp message",
                "send a whatsapp",
                "message on whatsapp",
                "write whatsapp",
                "send message in whatsapp",
                "send message on whatsapp",
                "send message to",
                "send a message to",
                    "send a message",
                "send message",
                "message to",
            ]
        ):
            handle_ai_whatsapp_flow(query=query)
            continue

        # 6. System Tasks (Includes local actions, OS closing, RAM, Disk, CPU)
        sys_resp = process_system_command(query)
        if sys_resp:
            speak(sys_resp)
            continue

        # 7. Web Tasks (Opens browser tabs, YouTube search, etc.)
        web_resp = process_web_command(query)
        if web_resp:
            speak(web_resp)
            continue

        # 8. Time Handler
        if "time" in query_lower:
            current_time = datetime.datetime.now().strftime("%I:%M %p")
            speak(f"The time is {current_time}.")
            continue

        # 9. Agentic Fallback: Vertex AI Cloud Engine
        print("\n[JARVIS]: Querying Gemini AI...")
        ai_resp = ask_gemini(query)
        speak(ai_resp)


if __name__ == "__main__":
    main()
    