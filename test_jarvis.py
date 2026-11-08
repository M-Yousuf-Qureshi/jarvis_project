"""
JARVIS self-test.  Run from your project folder (with the venv active):

    python test_jarvis.py              safe tests only (no sending, no popups)
    python test_jarvis.py --email      also emails a small test file to yourself
    python test_jarvis.py --whatsapp   also sends a small test file to your own WhatsApp
    python test_jarvis.py --live       also takes a screenshot and adds a test item to your to-do list

The safe tests never send anything. They only create (and then delete) one small
test file in your Downloads folder.
"""
import importlib
import os
import sys
import time
import traceback
from datetime import datetime

ARGS = set(sys.argv[1:])
RESULTS = []


def check(name, condition, detail=""):
    RESULTS.append((name, bool(condition), detail))
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}" + (f"  ->  {detail}" if detail and not condition else ""))


def section(title):
    print(f"\n=== {title} ===")


def guarded(title, fn):
    section(title)
    try:
        fn()
    except Exception:
        RESULTS.append((f"{title} (crashed)", False, ""))
        print("  [FAIL] test crashed:")
        traceback.print_exc()


# ---------------------------------------------------------------- 1. packages
def test_packages():
    for module, install in [
        ("pypdf", "pypdf"), ("docx", "python-docx"), ("psutil", "psutil"),
        ("pyautogui", "pyautogui"), ("speech_recognition", "SpeechRecognition"),
        ("pyttsx3", "pyttsx3"), ("requests", "requests"), ("wikipedia", "wikipedia"),
        ("google.genai", "google-genai"), ("dotenv", "python-dotenv"),
    ]:
        try:
            importlib.import_module(module)
            check(f"package {module}", True)
        except Exception as e:
            check(f"package {module}", False, f"run: python -m pip install {install}  ({e})")


# ---------------------------------------------------------------- 2. config
def test_config():
    import config
    check("config.SENDER_EMAIL set", bool(getattr(config, "SENDER_EMAIL", None)), "add SENDER_EMAIL to .env")
    check("config.SENDER_PASSWORD set", bool(getattr(config, "SENDER_PASSWORD", None)), "add SENDER_PASSWORD (Gmail app password) to .env")
    check("config.MY_PHONE set", bool(getattr(config, "MY_PHONE", None)))
    contacts = getattr(config, "CONTACTS", {})
    check("config.CONTACTS has 'myself'", "myself" in contacts)
    for name, info in contacts.items():
        ok = isinstance(info, dict) and info.get("phone", "").startswith("+") and ("email" not in info or "@" in info["email"])
        check(f"contact '{name}' has +phone (and a valid email if set)", ok, str(info))


# ---------------------------------------------------------------- 3. logic
def test_logic():
    import main
    for text, expected in [("yes please send it", True), ("ok", True), ("yes proceed it", True),
                           ("no", False), ("don't send it", False), ("cancel", False),
                           ("book", False), ("none", False), (None, False)]:
        check(f"confirm {text!r} -> {expected}", main.is_affirmative(text) == expected)

    for text, expected in [("stop and quit", True), ("bye", True), ("exit", True), ("jarvis stop", True),
                           ("stop music", False), ("send file stop sign report to ali now please", False)]:
        check(f"exit {text!r} -> {expected}", main.is_exit_command(text) == expected)

    for text, expected in [("send resume pdf to zeeshan on whatsapp", ("resume pdf", "zeeshan")),
                           ("send resume to my", ("resume", "myself")),
                           ("now send pdf document to through whatsapp", ("pdf document", "")),
                           ("email file to huzaifa via gmail", ("file", "huzaifa"))]:
        got = main._split_file_and_recipient(text)
        check(f"split {text!r}", got == expected, f"got {got}")

    check("recipient 'send it to syed soheb' -> 'syed soheb'", main._clean_recipient("send it to syed soheb") == "syed soheb")
    check("recipient 'my' -> 'myself'", main._clean_recipient("my") == "myself")

    for text, count, expected in [("second one", 3, 1), ("the first one", 3, 0), ("third", 3, 2), ("cancel", 3, None)]:
        check(f"choice {text!r} -> {expected}", main._parse_choice(text, count) == expected)

    for text, expected in [("send my latest download to zeeshan", "document"), ("summarize research article", "summarize"),
                           ("summarize my clipboard", "clipboard"), ("good morning jarvis", "briefing"),
                           ("send message to ali", None), ("what is the time", None)]:
        check(f"route {text!r} -> {expected}", main._extra_route(text) == expected, f"got {main._extra_route(text)}")


# ---------------------------------------------------------------- 4. wake word
def test_wake_word():
    from modules.stt_engine import split_wake_word
    for text, expected in [("jarvis send pdf to ali", (True, "send pdf to ali")),
                           ("hey jarvis, what time is it", (True, "what time is it")),
                           ("travis open chrome", (True, "open chrome")),
                           ("jarvis", (True, "")),
                           ("send pdf to ali", (False, "send pdf to ali")),
                           ("please send the document to jarvis later", (False, "please send the document to jarvis later"))]:
        got = split_wake_word(text)
        check(f"wake {text!r}", got == expected, f"got {got}")


# ---------------------------------------------------------------- 5. search
def test_files():
    from modules import system_tasks as st
    kw, exts = st.parse_spoken_file_query("my resume pdf")
    check("spoken query 'my resume pdf' -> resume + .pdf", kw == "resume" and exts == {".pdf"}, f"got {kw}, {exts}")

    downloads = os.path.join(os.path.expanduser("~"), "Downloads")
    os.makedirs(downloads, exist_ok=True)
    path = os.path.join(downloads, "jarvis_selftest_report.txt")
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write("JARVIS self test document. " * 40)
        found = st.find_local_documents_ranked("jarvis selftest report", max_results=3)
        check("search finds the test file", bool(found) and os.path.basename(found[0][1]) == "jarvis_selftest_report.txt",
              f"got {found[:1]}")
        latest = st.find_latest_file()
        check("latest file in Downloads exists", bool(latest), "Downloads folder empty?")
        text = st.extract_document_text(path)
        check("document text extraction", bool(text) and "self test" in text.lower())
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    check("search for nonsense returns nothing", not st.find_local_documents_ranked("zzqxjw nothing here"))


# ---------------------------------------------------------------- 6. system
def test_system():
    from modules import system_tasks as st
    check("battery command answers", "battery" in (st.process_system_command("battery status") or "").lower()
          or "battery" in (st.process_system_command("check battery") or "").lower())
    check("cpu command answers", "cpu" in (st.process_system_command("check cpu") or "").lower())
    check("arithmetic answers locally", st.process_system_command("calculate 5 plus 5") == "The answer is 10.")
    check("date answers", "Today is" in (st.process_system_command("what is today's date") or ""))

    parsed = st.parse_reminder("remind me in 20 minutes to pray")
    ok = bool(parsed) and 19 * 60 <= (parsed[0] - datetime.now()).total_seconds() <= 21 * 60 and "pray" in parsed[1]
    check("reminder 'in 20 minutes to pray' parsed", ok, f"got {parsed}")


# ---------------------------------------------------------------- 7. web / whatsapp
def test_web():
    from modules import web_tasks as wt
    check("phone: 0300... -> +92316...", wt._normalize_phone("03001234567") == "+923001234567")
    check("resolve 'myself'", bool(wt.resolve_whatsapp_phone("myself")))
    check("resolve 'zeeshan'", bool(wt.resolve_whatsapp_phone("zeeshan")))
    check("resolve unknown name -> None", wt.resolve_whatsapp_phone("nobodyxyz") is None)
    weather = wt.get_weather_info("weather in Islamabad")
    check("live weather answers", "Unable" not in weather, weather)


# ---------------------------------------------------------------- 8. AI
def test_ai():
    from modules import ai_engine
    reply = ai_engine.ask_gemini("Reply with the single word: ready")
    check("Gemini answers", bool(reply) and "error" not in reply.lower() and "failed" not in reply.lower(), reply)


# ---------------------------------------------------------------- 8b. new features (offline logic)
def test_new_features():
    import main
    from datetime import date, datetime, timedelta
    from modules import contacts, prayer

    for text, expected in [
        ("mark all emails from linkedin as read", "cleanup"),
        ("clean my inbox", "cleanup"),
        ("mark all job alerts as read", "cleanup"),
        ("mark the first one as read", "inbox"),
        ("add contact zohaib number 0300 1234567", "contact"),
        ("show my contacts", "contact"),
        ("what is on my screen", "screen"),
        ("explain this error", "screen"),
        ("take a screenshot", None),
        ("prayer times", "prayer"),
        ("when is the next prayer", "prayer"),
        ("turn on prayer alerts", "prayer"),
        ("when is asr", "prayer"),
        ("remind me in 20 minutes to pray", None),
    ]:
        got = main._extra_route(text)
        check(f"route {text!r} -> {expected}", got == expected, f"got {got}")

    for text, expected in [
        ("mark all emails from linkedin as read", "linkedin"),
        ("mark all job alerts as read", "job alerts"),
        ("clean my inbox", ""),
    ]:
        got = main._cleanup_sender(text)
        check(f"cleanup sender {text!r} -> {expected!r}", got == expected, f"got {got!r}")

    check("digits from words", contacts.spoken_to_digits("zero three double zero one two three four five six seven") == "03001234567")
    check("digits from text", contacts.spoken_to_digits("0300 1234567") == "03001234567")
    check("phone 0300... -> +92", contacts.normalize_phone("03001234567") == "+923001234567")
    check("phone 300... -> +92", contacts.normalize_phone("3001234567") == "+923001234567")
    check("phone too short -> None", contacts.normalize_phone("0300") is None)
    check("spoken email", contacts.spoken_to_email("zohaib at gmail dot com") == "example@example.com")
    check("bad email -> None", contacts.spoken_to_email("hello there") is None)
    check("contact name cleaned", contacts.clean_name("a new contact called Zohaib") == "zohaib")
    got = main._split_contact_phrase("zohaib number 0300 1234567")
    check("contact phrase split", got == ("zohaib", "number 0300 1234567"), f"got {got}")

    check("prayer name 'johar' -> Dhuhr", prayer._find_prayer_name("when is johar") == "Dhuhr")

    # prayer logic with fixed times, so it does not need the internet
    real = prayer.get_timings
    hours = {"Fajr": 5, "Dhuhr": 12, "Asr": 16, "Maghrib": 19, "Isha": 20}
    prayer.get_timings = lambda day=None: {
        n: datetime.combine(day or date.today(), datetime.min.time()) + timedelta(hours=h) for n, h in hours.items()
    }
    try:
        base = datetime.combine(date.today(), datetime.min.time())
        check("next prayer at 1 pm is Asr", prayer.next_prayer(base + timedelta(hours=13))[0] == "Asr")
        after = prayer.next_prayer(base + timedelta(hours=22))
        check("after Isha the next prayer is tomorrow's Fajr", after[0] == "Fajr" and after[1].date() == date.today() + timedelta(days=1))
        state = {}
        first = prayer.pop_due(state, base + timedelta(hours=16, minutes=1), force=True)
        again = prayer.pop_due(state, base + timedelta(hours=16, minutes=2), force=True)
        late = prayer.pop_due({}, base + timedelta(hours=16, minutes=30), force=True)
        check("alert fires once at Asr time", first == ["Asr"] and again == [], f"{first} {again}")
        check("alert does not fire half an hour late", late == [], f"{late}")
    finally:
        prayer.get_timings = real


def test_prayer_api():
    from modules import prayer
    timings = prayer.get_timings()
    check("prayer times fetched from the internet", bool(timings) and set(timings) == set(prayer.PRAYERS),
          "needs internet; check PRAYER_CITY in config.py")


# ---------------------------------------------------------------- 9. optional live tests
def make_test_file():
    path = os.path.join(os.path.expanduser("~"), "Downloads", "jarvis_selftest_attachment.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("This file was sent by the JARVIS self test.\n")
    return path


def test_email_live():
    import config, main
    path = make_test_file()
    try:
        ok = main.send_email_with_attachment(config.SENDER_EMAIL, "JARVIS self test", "Attachment test.", path)
        check("email with attachment sent to yourself (check your inbox)", ok)
    finally:
        os.remove(path)


def test_whatsapp_live():
    from modules import web_tasks as wt
    path = make_test_file()
    print("  Do NOT touch the keyboard or mouse for about 30 seconds...")
    try:
        ok = wt.send_whatsapp_file("myself", path)
        check("WhatsApp file sent to yourself (check your WhatsApp)", ok)
    finally:
        time.sleep(2)
        os.remove(path)


def test_live():
    from modules import system_tasks as st
    check("screenshot saved", "saved" in st.take_screenshot().lower())
    reply = st.process_system_command("add jarvis selftest item to my to do list") or ""
    check("to-do item added (remove 'jarvis selftest item' afterwards)", "added" in reply.lower(), reply)


# ---------------------------------------------------------------- run
if __name__ == "__main__":
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, os.getcwd())

    guarded("1. Packages", test_packages)
    guarded("2. Config and contacts", test_config)
    guarded("3. Command logic (confirmations, exit, routing)", test_logic)
    guarded("4. Wake word", test_wake_word)
    guarded("5. File search and reading", test_files)
    guarded("6. System commands and reminders", test_system)
    guarded("7. WhatsApp numbers and weather", test_web)
    guarded("8. Gemini AI", test_ai)
    guarded("8b. New features (contacts, inbox cleanup, screen, prayer: offline logic)", test_new_features)
    guarded("8c. Prayer times (internet)", test_prayer_api)
    if "--email" in ARGS:
        guarded("9a. Live email test", test_email_live)
    if "--whatsapp" in ARGS:
        guarded("9b. Live WhatsApp test", test_whatsapp_live)
    if "--live" in ARGS:
        guarded("9c. Live screenshot and to-do test", test_live)

    failed = [r for r in RESULTS if not r[1]]
    print("\n" + "=" * 50)
    print(f"RESULT: {len(RESULTS) - len(failed)} passed, {len(failed)} failed")
    if failed:
        print("\nFailed tests:")
        for name, _, detail in failed:
            print(f" - {name}" + (f"  ({detail})" if detail else ""))
    print("=" * 50)
    sys.exit(1 if failed else 0)
