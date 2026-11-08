import os
import re
import subprocess
import time
import webbrowser
from urllib.parse import quote, urlencode
import pyautogui
import requests
import wikipedia
import config

try:
    import pywhatkit
except Exception as e:
    print(f"[Web Tasks Warning]: pywhatkit import issue: {e}")
    pywhatkit = None


def get_weather_info(query: str) -> str:
    """Fetches real-time weather details for a requested city using wttr.in."""
    city = "Islamabad"
    query_lower = query.lower()

    if " in " in query_lower:
        city = query_lower.split(" in ")[-1].strip()
    elif " for " in query_lower:
        city = query_lower.split(" for ")[-1].strip()

    city = {"isb": "Islamabad"}.get(city, city)

    # Clean punctuation
    city = city.replace("?", "").replace(".", "").strip()
    if not city:
        city = "Islamabad"

    try:
        url = f"https://wttr.in/{quote(city)}?format=j1"
        response = requests.get(url, timeout=5)
        if response.status_code == 200:
            data = response.json()
            curr = data["current_condition"][0]
            temp_c = curr["temp_C"]
            desc = curr["weatherDesc"][0]["value"]
            return f"The current weather in {city.capitalize()} is {desc} with a temperature of {temp_c}°C."
    except Exception as e:
        print(f"[Weather Fetch Error]: {e}")

    return f"Unable to fetch live weather details for {city} right now."


def send_whatsapp_message(target: str, message: str) -> bool:
    """Delivers a WhatsApp message to a phone number or contact name."""
    phone_no = None
    clean_target = target.lower().strip()

    for prefix in [
        "send message to",
        "send a message to",
        "message to",
        "send it to",
        "send to",
        "to ",
    ]:
        if clean_target.startswith(prefix):
            clean_target = clean_target.replace(prefix, "").strip()

    if clean_target in ["myself", "me", "my self", "my number", "my phone"]:
        if hasattr(config, "MY_PHONE"):
            phone_no = config.MY_PHONE
        elif "myself" in config.CONTACTS:
            contact_info = config.CONTACTS["myself"]
            phone_no = (
                contact_info.get("phone")
                if isinstance(contact_info, dict)
                else contact_info
            )

    if not phone_no and clean_target in config.CONTACTS:
        contact_info = config.CONTACTS[clean_target]
        if isinstance(contact_info, dict) and "phone" in contact_info:
            phone_no = contact_info["phone"]
        elif isinstance(contact_info, str) and (
            contact_info.startswith("+") or contact_info.isdigit()
        ):
            phone_no = contact_info

    elif not phone_no and (
        clean_target.startswith("+") or clean_target.replace(" ", "").isdigit()
    ):
        phone_no = clean_target.replace(" ", "")

    if not phone_no:
        print(
            f"[WhatsApp]: Could not resolve a phone number for '{target}'. "
            f"Opened WhatsApp Web - please select the contact and paste: '{message}'"
        )
        open_in_chrome("https://web.whatsapp.com")
        return False

    try:
        if pywhatkit:
            print(f"[WhatsApp]: Opening WhatsApp Web for {phone_no}...")
            pywhatkit.sendwhatmsg_instantly(
                phone_no=phone_no,
                message=message,
                wait_time=15,
                tab_close=False,
            )
            time.sleep(3)
            pyautogui.press("enter")
            print("[WhatsApp]: Enter key sent successfully.")
            time.sleep(2)
            return True
        else:
            clean_phone = phone_no.lstrip("+")
            webbrowser.open(
                f"https://web.whatsapp.com/send?phone={clean_phone}&text={quote(message)}"
            )
            return True
    except Exception as e:
        print(f"[WhatsApp Error]: {e}")
        return False


def open_in_chrome(url: str) -> bool:
    """Helper function to open a URL specifically in Google Chrome on Windows."""
    chrome_paths = [
        "C:/Program Files/Google/Chrome/Application/chrome.exe %s",
        "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe %s",
        os.path.expanduser("~")
        + "/AppData/Local/Google/Chrome/Application/chrome.exe %s",
    ]

    for path in chrome_paths:
        try:
            browser = webbrowser.get(path)
            browser.open(url)
            return True
        except Exception:
            continue

    webbrowser.open(url)
    return False


# =====================================================================
# WHATSAPP FILE / DOCUMENT SENDING (NEW)
# =====================================================================

_WA_PREFIXES = [
    "send message to",
    "send a message to",
    "message to",
    "send it to",
    "send to",
    "to ",
]


def _normalize_phone(raw) -> str | None:
    """Cleans a phone number. Local Pakistani numbers (03xx...) become +92 numbers."""
    if not raw:
        return None
    number = str(raw).strip().replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    if number.startswith("00"):
        number = "+" + number[2:]
    elif number.startswith("0") and len(number) == 11:
        number = "+92" + number[1:]
    digits = number.lstrip("+")
    if not digits.isdigit() or len(digits) < 10:
        return None
    return "+" + digits


def resolve_whatsapp_phone(target: str) -> str | None:
    """
    Resolves a spoken name ('ali', 'myself') or a spoken number to a phone number
    using config.MY_PHONE / config.CONTACTS. Returns None if it cannot be resolved.
    """
    clean = target.lower().strip()
    for prefix in _WA_PREFIXES:
        if clean.startswith(prefix):
            clean = clean.replace(prefix, "", 1).strip()

    contacts = getattr(config, "CONTACTS", {}) or {}

    def phone_from(info):
        if isinstance(info, dict):
            return _normalize_phone(info.get("phone") or info.get("whatsapp"))
        return _normalize_phone(info)

    # 1. "myself"
    if clean in ["myself", "me", "my self", "my number", "my phone"]:
        if hasattr(config, "MY_PHONE"):
            return _normalize_phone(config.MY_PHONE)
        if "myself" in contacts:
            return phone_from(contacts["myself"])
        return None

    # 2. Exact contact name
    if clean in contacts:
        phone = phone_from(contacts[clean])
        if phone:
            return phone

    # 3. Partial contact name ("ali" matches "ali khan")
    for name, info in contacts.items():
        name_l = str(name).lower()
        if clean and (clean in name_l or name_l in clean):
            phone = phone_from(info)
            if phone:
                return phone

    # 4. A spoken/typed number
    return _normalize_phone(clean)


def _copy_file_to_clipboard(file_path: str) -> bool:
    """Puts the FILE itself on the Windows clipboard (like Ctrl+C in Explorer)."""
    try:
        safe_path = os.path.abspath(file_path).replace("'", "''")
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", f"Set-Clipboard -LiteralPath '{safe_path}'"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode != 0:
            print(f"[WhatsApp File Error]: Clipboard failed: {result.stderr.strip()}")
        return result.returncode == 0
    except Exception as e:
        print(f"[WhatsApp File Error]: Clipboard error: {e}")
        return False


def send_whatsapp_file(
    target: str,
    file_path: str,
    caption: str = "",
    load_wait: int = 20,
) -> bool:
    """
    Sends a document/PDF/image to a WhatsApp contact through WhatsApp Web.
    Requires WhatsApp Web to be already logged in (QR scanned) in your Chrome.
    Method: open the contact's chat -> copy the file to the clipboard -> paste -> Enter.
    """
    if not file_path or not os.path.isfile(file_path):
        print(f"[WhatsApp File Error]: File not found: {file_path}")
        return False

    size_mb = os.path.getsize(file_path) / (1024 * 1024)
    if size_mb > 100:
        print(f"[WhatsApp File Error]: File is {size_mb:.1f} MB (WhatsApp limit is 100 MB).")
        return False

    phone_no = resolve_whatsapp_phone(target)
    if not phone_no:
        print(f"[WhatsApp File]: Could not resolve a phone number for '{target}'.")
        return False

    try:
        print(f"[WhatsApp File]: Opening chat with {phone_no}...")
        open_in_chrome(f"https://web.whatsapp.com/send?phone={phone_no.lstrip('+')}")

        # Wait for WhatsApp Web to load the chat and focus the message box
        time.sleep(load_wait)

        if not _copy_file_to_clipboard(file_path):
            return False

        pyautogui.hotkey("ctrl", "v")
        time.sleep(4)  # wait for the attachment preview to appear

        if caption:
            pyautogui.write(caption, interval=0.02)
            time.sleep(0.5)

        pyautogui.press("enter")
        time.sleep(3)
        print("[WhatsApp File]: File sent.")
        return True
    except Exception as e:
        print(f"[WhatsApp File Error]: {e}")
        return False


# =====================================================================
# SPOKEN-QUERY CLEANING FOR WIKIPEDIA AND YOUTUBE (FIXES)
# =====================================================================

# Words that must not start or end a topic: "ok now tell me about the" -> no topic at all
_TOPIC_LEADING = {"ok", "okay", "now", "please", "then", "so", "hey", "the", "a", "an", "about", "of", "and"}
_TOPIC_TRAILING = {"the", "a", "an", "of", "about", "is", "are", "please", "to", "in", "on", "and", "for"}

_WIKI_TRIGGER_RE = re.compile(r"\b(?:search wikipedia for|tell me about|who is|what is)\b\s*(.*)$")

# Whole-word matching: the old substring check skipped "who is" questions containing
# "pc" (specific), "day" (Monday), "you" (YouTube) and so on.
_WIKI_SKIP_RE = re.compile(
    r"\b(?:weather|specifications?|laptops?|systems?|pc|days?|dates?|times?|tomorrow|today|"
    r"anything you want|updates?|new inventions?|ai field|you|your|yours|yourself|"
    r"situation|current|news)\b"
)


def _clean_topic(raw: str) -> str:
    """'the eiffel tower please' -> 'eiffel tower'.  'the' / 'ok now the' -> ''."""
    words = re.sub(r"\b(?:wikipedia|jarvis)\b", " ", raw.lower()).split()
    while words and words[0] in _TOPIC_LEADING:
        words.pop(0)
    while words and words[-1] in _TOPIC_TRAILING:
        words.pop()
    topic = " ".join(words).strip()
    return topic if len(topic) > 2 else ""


def _wikipedia_summary(topic: str) -> str | None:
    """Two-sentence summary, or None. Handles ambiguous titles and near-miss spellings."""
    for _ in range(2):
        try:
            return wikipedia.summary(topic, sentences=2, auto_suggest=False)
        except wikipedia.exceptions.DisambiguationError as e:
            if not e.options:
                return None
            topic = e.options[0]
        except wikipedia.exceptions.PageError:
            found = wikipedia.search(topic, results=1)
            if not found:
                return None
            topic = found[0]
        except Exception as e:
            print(f"[Wikipedia Error]: {e}")
            return None
    return None


def _extract_song(query_lower: str) -> str:
    """
    'jarvis play look what you made me do on youtube' -> 'look what you made me do'.
    The old version used .replace("ok", "") and .replace("play", ""), which also cut
    letters out of song names ("Look", "Brooklyn", "Playboi Carti").
    """
    q = re.sub(r"\b(?:jarvis|ok|okay|please|now)\b", " ", query_lower)
    q = re.sub(r"\bopen youtube(?:\s+and)?\b", " ", q)
    q = re.sub(r"\b(?:on|in) youtube\b", " ", q)
    q = re.sub(r"\bplay\b(?:\s+(?:some|a))?(?:\s+(?:songs?|music))?", " ", q, count=1)
    song = re.sub(r"\s+", " ", q).strip()
    return song


def _linkedin_command(query: str) -> str | None:
    """Handle LinkedIn navigation and explain handoffs for account actions."""
    if re.match(r"^(?:please )?apply (?:for |to )?(?:this|that|the current) (?:job|position)\b", query):
        return ("Open the job listing and select Apply or Easy Apply. Review the application "
                "before submitting it yourself. I can help draft answers if you give me the questions.")
    if re.match(r"^(?:please )?like (?:this(?: current)?|that|the current) (?:linkedin )?post\b", query):
        return "Use Like on the LinkedIn post you mean. I can't identify or click the current post."
    if re.match(r"^(?:please )?(?:post a comment|comment) (?:on|in) (?:this(?: current)?|that|the current) (?:linkedin )?post\b", query):
        return ("Use Comment on the LinkedIn post you mean. If you tell me what the post says "
                "and what you want to say, I can help draft a comment for you to review.")

    if not re.search(r"\blinked\s*in\b", query):
        return None
    if not (re.search(r"\b(?:search|find|show|look for|browse)\b", query)
            and re.search(r"\b(?:jobs?|internships?|vacancies|openings)\b", query)):
        return None

    cleaned = re.sub(
        r"\b(?:on|in|through|using|via) (?:the )?linked\s*in(?: (?:app|application|website))?\b",
        " ", query,
    )
    cleaned = re.sub(r"\blinked\s*in(?: (?:app|application|website))?\b", " ", cleaned)
    location_match = re.search(r"\b(?:in|near) +([\w ,.'-]+?)(?=\s+(?:past|last|today)\b|[?!]|$)", cleaned)
    location = location_match.group(1).strip(" .,") if location_match else ""
    topic = cleaned[:location_match.start()] if location_match else cleaned
    topic = re.sub(
        r"\b(?:please|jarvis|search|find|show|browse|look for|me|for|a|an|the|recently|recent|latest|"
        r"jobs?|internships?|vacancies|openings|and|or|past (?:week|month)|last (?:week|month|24 hours)|today)\b",
        " ", topic,
    )
    keywords = " ".join(topic.split()).strip(" ,.!?")
    filters = {}
    if keywords:
        filters["keywords"] = keywords
    if location:
        filters["location"] = location.title()
    if re.search(r"\binternships?\b", query) and not re.search(r"\b(?:jobs?|vacancies|openings)\b", query):
        filters["f_JT"] = "I"
    if re.search(r"\b(?:today|last 24 hours)\b", query):
        filters["f_TPR"] = "r86400"
    elif re.search(r"\b(?:past|last) month\b", query):
        filters["f_TPR"] = "r2592000"
    elif re.search(r"\b(?:recently|recent|latest|(?:past|last) week)\b", query):
        filters["f_TPR"] = "r604800"

    url = "https://www.linkedin.com/jobs/search/"
    if filters:
        url += "?" + urlencode(filters)
    if not webbrowser.open(url):
        return "I couldn't open LinkedIn Jobs in your browser."
    place = f" in {location.title()}" if location else ""
    date_range = {"r86400": " from the last 24 hours", "r604800": " from the past week",
                  "r2592000": " from the past month"}.get(filters.get("f_TPR"), "")
    return f"Opening LinkedIn Jobs results{place}{date_range}."


def process_web_command(query: str) -> str | None:
    """Processes browser actions, web app launchers, media playback, weather, and web searches."""
    query_lower = query.lower()

    linkedin_reply = _linkedin_command(query_lower.strip())
    if linkedin_reply:
        return linkedin_reply

    sites = {"chatgpt": "https://chatgpt.com/", "linkedin": "https://www.linkedin.com/"}
    launch = r"(?:open|launch|go to) (?:the )?(?:app )?(chat\s*gpt|linked\s*in)(?: app(?:lication)?)?"
    site = re.fullmatch(launch + r"[?.!]*", query_lower.strip())
    if not site:
        repeated = re.fullmatch(r"(open linkedin) +\1[?.!]*", query_lower.strip())
        if repeated:
            site = re.fullmatch(launch, repeated.group(1))
    if site:
        name = re.sub(r"\s+", "", site.group(1))
        label = {"chatgpt": "ChatGPT", "linkedin": "LinkedIn"}[name]
        return f"Opening {label}." if webbrowser.open(sites[name]) else f"I couldn't open {label}."

    if re.search(r"\bsearch\b.*\b(?:research (?:articles?|papers?)|scholarly articles?)\b", query_lower):
        topic = re.split(r"\b(?:research (?:articles?|papers?)|scholarly articles?)\b", query_lower, maxsplit=1)[1]
        topic = re.sub(r"^\s*(?:according to|about|on|in|for)\s+", "", topic).strip(" ?.!")
        url = f"https://scholar.google.com/scholar?q={quote(topic or 'artificial intelligence')}"
        return "Opening matching papers in Google Scholar." if webbrowser.open(url) else "I couldn't open Google Scholar."

    if re.search(r"\b(?:current (?:situation|status)|latest news|current news)\b", query_lower) and "pakistan" in query_lower:
        return ("Opening recent news results for your question."
                if webbrowser.open(f"https://news.google.com/search?q={quote(query)}")
                else "I couldn't open the news results.")

    if re.fullmatch(r"(?:tell me about|what do you know about) (?:me|myself)[ ?!.]*", query_lower):
        return None

    # --- 1. Live Weather Handler ---
    if "weather" in query_lower or "temperature" in query_lower:
        return get_weather_info(query)

    # --- 2. Clean & Play YouTube Music ---
    # FIX: whole word only, so "display settings" no longer starts YouTube
    elif re.search(r"\bplay\b", query_lower):
        song = _extract_song(query_lower)
        target = song if (song and song != "music") else "trending songs"
        if pywhatkit:
            pywhatkit.playonyt(target)
        else:
            webbrowser.open(
                f"https://www.youtube.com/results?search_query={quote(target)}"
            )
        return f"Playing {target} on YouTube."

    # --- 3. WhatsApp Web Launcher ---
    elif any(
        k in query_lower
        for k in [
            "open whatsapp",
            "whatsapp web",
            "launch whatsapp",
            "open app whatsapp",
        ]
    ) and not any(w in query_lower for w in ["send", "message", "write", "text"]):
        open_in_chrome("https://web.whatsapp.com")
        return "Opening WhatsApp Web in Chrome."

    # --- 4. Web Application Launchers ---
    elif any(
        k in query_lower
        for k in [
            "open wikipedia",
            "launch wikipedia",
            "go to wikipedia",
            "wikipedia.com",
        ]
    ):
        webbrowser.open("https://www.wikipedia.org")
        return "Opening Wikipedia."

    elif any(
        k in query_lower
        for k in ["open email", "open mail", "open mailbox", "open gmail"]
    ):
        webbrowser.open("https://mail.google.com")
        return "Opening Gmail."

    elif any(
        k in query_lower
        for k in [
            "open youtube",
            "launch youtube",
            "go to youtube",
            "youtube.com",
        ]
    ):
        webbrowser.open("https://youtube.com")
        return "Opening YouTube."

    elif "search youtube for" in query_lower:
        search_term = query_lower.split("search youtube for")[-1].strip()
        webbrowser.open(
            f"https://www.youtube.com/results?search_query={quote(search_term)}"
        )
        return f"Searching YouTube for {search_term}."

    elif (
        any(
            k in query_lower
            for k in [
                "open google",
                "launch google",
                "go to google",
                "google.com",
            ]
        )
        and "search" not in query_lower
    ):
        webbrowser.open("https://google.com")
        return "Opening Google."

    # --- 5. Wikipedia Summaries ---
    elif _WIKI_TRIGGER_RE.search(query_lower) and not _WIKI_SKIP_RE.search(query_lower):
        topic = _clean_topic(_WIKI_TRIGGER_RE.search(query_lower).group(1))
        if not topic:
            # Speech recognition cut the sentence off ("ok now tell me about the")
            return "I didn't catch the topic. Try saying: tell me about Pakistan."
        summary = _wikipedia_summary(topic)
        if summary:
            return f"According to Wikipedia: {summary}"
        # No article found: return None so the Gemini fallback in main.py answers instead.
        print(f"[Wikipedia]: No article for '{topic}'. Falling back to Gemini.")
        return None

    # --- 6. Google Search Fallback ---
    elif any(
        k in query_lower
        for k in ["search google for", "search for", "google search"]
    ):
        search_query = (
            query_lower.replace("search google for", "")
            .replace("search for", "")
            .replace("google search", "")
            .strip()
        )
        if search_query:
            if pywhatkit:
                pywhatkit.search(search_query)
            else:
                webbrowser.open(
                    f"https://www.google.com/search?q={quote(search_query)}"
                )
            return f"Searching Google for {search_query}."

    return None
