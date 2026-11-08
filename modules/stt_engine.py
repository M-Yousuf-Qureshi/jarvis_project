import queue
import re
import time

import speech_recognition as sr

import config
from modules.command_text import normalize_command

# =====================================================================
# SETTINGS (all optional: add any of these to config.py to override)
#   WAKE_WORD_ENABLED = True       turn the wake word on/off
#   WAKE_WORDS        = [...]      extra spellings the recogniser may produce
#   FOLLOWUP_SECONDS  = 15         stay awake this long after a command
#   LANGUAGE          = "en-US"    default language
#   URDU_LANGUAGE     = "ur-PK"    language used by "speak Urdu"
# =====================================================================

WAKE_WORD_ENABLED = getattr(config, "WAKE_WORD_ENABLED", True)
FOLLOWUP_SECONDS = getattr(config, "FOLLOWUP_SECONDS", 15)
ENGLISH_LANGUAGE = getattr(config, "LANGUAGE", "en-US")
URDU_LANGUAGE = getattr(config, "URDU_LANGUAGE", "ur-PK")

# Google often mishears "Jarvis". These spellings all count as the wake word.
_DEFAULT_WAKE_WORDS = [
    "jarvis", "jarvish", "jarvas", "jervis", "jarvice", "gar vis",
    "travis", "service", "jar vis",
    "جارویس", "جاروس", "جاروِس",
]
WAKE_WORDS = [w.lower() for w in (getattr(config, "WAKE_WORDS", None) or _DEFAULT_WAKE_WORDS)]

# The wake word must appear within the first few words of what you said
_WAKE_SEARCH_WORDS = 3

_URDU_ON = re.compile(
    r"\b(speak|switch to|change to|talk in|use)\s+urdu\b|اردو"
)
_ENGLISH_ON = re.compile(
    r"\b(speak|switch to|change to|talk in|use)\s+english\b|انگلش|انگریزی|انگلیش"
)

_language = ENGLISH_LANGUAGE
_awake_until = 0.0
_followup_pending = False

# Commands typed in the GUI box wait here. take_command() hands them out before listening.
_typed = queue.Queue()
_last_typed = False

_recognizer = sr.Recognizer()
_recognizer.dynamic_energy_threshold = True
_recognizer.operation_timeout = 6
_recognizer.pause_threshold = getattr(config, "PAUSE_THRESHOLD", 1.0)  # Silence duration before ending a phrase


# ---------------------------------------------------------------------
# Language
# ---------------------------------------------------------------------

def get_language() -> str:
    return _language


def set_language(code: str) -> None:
    global _language
    _language = code
    print(f"[STT]: Recognition language set to {code}")


def _say(text: str) -> None:
    """Speaks through tts_engine at call time, so main.py's one-voice-at-a-time lock applies."""
    try:
        from modules import tts_engine

        tts_engine.speak(text)
    except Exception as e:
        print(f"[STT Warning]: Could not speak '{text}': {e}")


# ---------------------------------------------------------------------
# Raw listening (used inside multi-step flows: "yes", "myself", file names...)
# ---------------------------------------------------------------------

def submit_typed_command(text: str) -> None:
    """Called by the GUI. The text is treated exactly like something you said (no wake word needed)."""
    text = normalize_command(text)
    if text:
        _typed.put(text.lower())


def _pop_typed() -> str | None:
    global _last_typed
    try:
        text = _typed.get_nowait()
    except queue.Empty:
        return None
    _last_typed = True
    print(f"\n[Typed]: {text}")
    return text


def last_input_was_typed() -> bool:
    return _last_typed


def take_command(*, start_timeout: int = 8) -> str:
    """
    Listens once and returns lowercased text, or "none". No wake word needed.
    A command typed in the GUI box is returned at once. It also answers JARVIS's
    questions ("Should I proceed?"), because every flow listens through this function.
    """
    global _last_typed
    _last_typed = False
    typed = _pop_typed()
    if typed:
        return typed

    try:
        with sr.Microphone() as source:
            print("\n[Listening...]")
            _recognizer.adjust_for_ambient_noise(source, duration=0.3)

            # Check keyboard input between microphone listening slices.
            audio, waited = None, 0
            while waited < start_timeout:
                typed = _pop_typed()
                if typed:
                    return typed
                try:
                    audio = _recognizer.listen(source, timeout=2, phrase_time_limit=10)
                    break
                except sr.WaitTimeoutError:
                    waited += 2
            if audio is None:
                print("[STT Error]: Listening timed out. No speech detected.")
                return _pop_typed() or "none"

            print("[Recognizing...]")
            query = _recognizer.recognize_google(audio, language=_language)
            print(f"[User Said]: {query}")
            typed = _pop_typed()
            return typed if typed else normalize_command(query)

    except sr.UnknownValueError:
        print("[STT]: Audio unclear; waiting for a command.")
        return _pop_typed() or "none"
    except sr.RequestError:
        print("[STT Error]: Speech Recognition service unreachable.")
        return _pop_typed() or "none"
    except Exception as e:
        print(f"[STT Unexpected Error]: {e}")
        time.sleep(1)   # avoids a tight error loop if the microphone is unplugged
        return "none"


# ---------------------------------------------------------------------
# Wake word
# ---------------------------------------------------------------------

def split_wake_word(text: str) -> tuple[bool, str]:
    """
    Returns (heard_wake_word, rest_of_sentence).
    'ok jarvis send pdf to ali' -> (True, 'send pdf to ali')
    'send pdf to ali'           -> (False, 'send pdf to ali')
    """
    t = (text or "").lower().strip()
    if not t or t == "none":
        return False, ""

    words = [w.strip(",.!?;:\"'") or w for w in t.split()]
    for wake in sorted(WAKE_WORDS, key=len, reverse=True):
        wake_parts = wake.split()
        n = len(wake_parts)
        for start in range(0, min(_WAKE_SEARCH_WORDS, len(words)) ):
            if words[start:start + n] == wake_parts:
                rest = words[:start] + words[start + n:]
                rest_text = " ".join(rest).strip(" ,.!?")
                # drop filler left over from "hey jarvis" / "ok jarvis"
                rest_text = re.sub(r"^(hey|hi|hello|ok|okay|اوکے|ہے)\s+", "", rest_text).strip()
                return True, rest_text
    return False, t


def _handle_language_switch(text: str) -> bool:
    """Handles 'speak Urdu' / 'speak English'. Returns True if the text was a switch command."""
    global _language
    if _ENGLISH_ON.search(text):
        set_language(ENGLISH_LANGUAGE)
        _say("Switching to English.")
        return True
    if _URDU_ON.search(text):
        set_language(URDU_LANGUAGE)
        _say("Switching to Urdu. Urdu commands are answered by the AI only.")
        return True
    return False


def listen_for_command() -> str:
    """
    Listening for the MAIN loop.
    - Asleep: ignores everything until it hears the wake word ("Jarvis, ...").
    - Awake: after each command it stays awake for FOLLOWUP_SECONDS, so you can
      keep talking without repeating the wake word.
    Returns the command text, or "none".
    """
    global _awake_until, _followup_pending

    if not WAKE_WORD_ENABLED:
        text = take_command()
        if text != "none" and _handle_language_switch(text):
            return "none"
        return text

    # The follow-up window starts when we begin listening again (after JARVIS has finished speaking)
    if _followup_pending:
        _awake_until = time.time() + FOLLOWUP_SECONDS
        _followup_pending = False

    awake = time.time() < _awake_until
    text = take_command()
    if text == "none":
        return "none"

    if _last_typed:
        # typed commands never need the wake word
        if _handle_language_switch(text):
            _awake_until = time.time() + FOLLOWUP_SECONDS
            return "none"
        _followup_pending = False
        _awake_until = 0.0
        return text

    heard, rest = split_wake_word(text)

    if not awake and not heard:
        print("[Wake]: Ignored (say 'Jarvis' first).")
        return "none"

    command = rest if heard else text

    # Only the wake word was said: ask what the user wants, then listen once more
    if heard and not command:
        _awake_until = time.time() + FOLLOWUP_SECONDS
        _say("Yes, Sir?")
        command = take_command()
        if command == "none":
            return "none"
        _, command = split_wake_word(command)

    if _handle_language_switch(command):
        _awake_until = time.time() + FOLLOWUP_SECONDS
        return "none"

    _followup_pending = True
    return command
