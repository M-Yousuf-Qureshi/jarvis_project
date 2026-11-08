import json
import os


def load_dotenv():
    """Load simple KEY=VALUE entries from the local .env file."""
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    if not os.path.isfile(env_path):
        return

    with open(env_path, encoding="utf-8") as env_file:
        for line in env_file:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


# Load environment variables from the local .env file
load_dotenv()
WAKE_WORD_ENABLED = True    # False turns the wake word off
FOLLOWUP_SECONDS = 15
WAKE_WORDS = ["jarvis", "travis"]   # replaces the default list

# --- Voice Settings ---
VOICE_INDEX = 1
SPEECH_RATE = 180
VOLUME_LEVEL = 1.0

# --- Speech Recognition Settings ---
LANGUAGE = "en-US"
PAUSE_THRESHOLD = 1.0

# --- API Keys ---
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

# --- Email Credentials ---
SENDER_EMAIL = os.getenv("SENDER_EMAIL")
SENDER_PASSWORD = os.getenv("SENDER_PASSWORD")



# Your phone and email are local environment settings.
MY_PHONE = os.getenv("MY_PHONE", "")
_self_contact = {"email": SENDER_EMAIL or "", "phone": MY_PHONE}
CONTACTS = {"myself": dict(_self_contact), "me": dict(_self_contact)}
BUILTIN_CONTACTS = set(CONTACTS)

# --- Contacts added by voice (saved in contacts.json) ---
CONTACTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "contacts.json")


def _load_saved_contacts():
    try:
        with open(CONTACTS_FILE, encoding="utf-8") as f:
            saved = json.load(f)
    except FileNotFoundError:
        return
    except Exception as e:
        print(f"[Config Warning]: Could not read contacts.json: {e}")
        return
    if isinstance(saved, dict):
        for name, info in saved.items():
            if isinstance(info, dict):
                CONTACTS[str(name).lower()] = info


_load_saved_contacts()

# --- Prayer times (modules/prayer.py) ---
# CHECK THE CITY: times differ by about 15 minutes between Islamabad and Karachi.
# You can also say "set prayer city to Karachi" to JARVIS.
PRAYER_CITY = "Islamabad"
PRAYER_COUNTRY = "Pakistan"
PRAYER_METHOD = 1   # 1 = University of Islamic Sciences, Karachi (common in Pakistan)
PRAYER_SCHOOL = 1   # 1 = Hanafi Asr time, 0 = Shafi
