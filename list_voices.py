import sys

import pyttsx3

try:
    import config
    current_index = getattr(config, "VOICE_INDEX", 0)
except Exception:
    current_index = 0

engine = pyttsx3.init("sapi5")
voices = engine.getProperty("voices")

print("\n--- Available System Voices ---")
urdu_found = False
for index, voice in enumerate(voices):
    name = voice.name or ""
    marker = "  <-- used by JARVIS (VOICE_INDEX)" if index == current_index else ""
    is_urdu = any(k in name.lower() for k in ("urdu", "pakistan", "uzma", "asad"))
    urdu_found = urdu_found or is_urdu
    tag = "  [URDU]" if is_urdu else ""
    print(f"Index: {index} | Name: {name}{tag}{marker}")
    print(f"          ID: {voice.id}")
print("-------------------------------\n")

if not urdu_found:
    print("No Urdu voice found. JARVIS can understand Urdu, but it will read replies in an English voice.\n")

# Optional test: python list_voices.py 1   -> speaks a sample with voice number 1
if len(sys.argv) > 1 and sys.argv[1].isdigit():
    chosen = int(sys.argv[1])
    if 0 <= chosen < len(voices):
        engine.setProperty("voice", voices[chosen].id)
        engine.say("Hello Sir, this is how I sound with this voice.")
        engine.runAndWait()
    else:
        print(f"Voice index {chosen} does not exist. Choose 0 to {len(voices) - 1}.")
