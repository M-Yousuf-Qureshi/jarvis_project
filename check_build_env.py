"""
Run before building:   python check_build_env.py
Checks that every library JARVIS needs is installed in THIS Python (the one PyInstaller will use),
and that your project files are in place. It only looks; it changes nothing.
Exit code 0 = ready to build, 1 = something required is missing.
"""
import importlib.util
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))

# import name -> pip name
REQUIRED = {
    "speech_recognition": "SpeechRecognition",
    "pyaudio": "PyAudio",
    "pyttsx3": "pyttsx3",
    "google.genai": "google-genai",
    "dotenv": "python-dotenv",
    "wikipedia": "wikipedia",
    "pywhatkit": "pywhatkit",
    "pyautogui": "pyautogui",
    "pygetwindow": "PyGetWindow",
    "psutil": "psutil",
    "requests": "requests",
    "pypdf": "pypdf",
    "docx": "python-docx",
    "bs4": "beautifulsoup4",
    "tkinter": "(comes with Python: reinstall Python with 'tcl/tk and IDLE' ticked)",
    "PyInstaller": "pyinstaller",
}
# Windows speech libraries: needed by pyttsx3 on most setups, so a warning rather than a hard stop
OPTIONAL = {"comtypes": "comtypes", "win32api": "pywin32"}

REQUIRED_FILES = ["gui.py", "main.py", "config.py"] + [
    os.path.join("modules", n) for n in
    ("ai_engine.py", "contacts.py", "email_tasks.py", "memory_db.py", "prayer.py", "proactive.py",
     "stt_engine.py", "system_tasks.py", "tts_engine.py", "web_tasks.py")
]
PRIVATE_FILES = [".env"]


def installed(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


problems = 0
print(f"Python: {sys.version.split()[0]}   ({sys.executable})")
print("PyInstaller must run with THIS Python, so build with:  python -m PyInstaller JARVIS_AI.spec\n")

print("Libraries")
for module, pip_name in REQUIRED.items():
    ok = installed(module)
    fix = pip_name if pip_name.startswith("(") else f"pip install {pip_name}"
    print(f"   ok      {module}" if ok else f"   MISSING {module:20} -> {fix}")
    problems += 0 if ok else 1
for module, pip_name in OPTIONAL.items():
    ok = installed(module)
    print(f"   ok      {module}" if ok else f"   warning {module:20} -> pip install {pip_name}  (voice may fail in the EXE without it)")

try:
    PyInstaller = __import__("PyInstaller")
    major = int(PyInstaller.__version__.split(".")[0])
    print(f"\nPyInstaller version: {PyInstaller.__version__}", "" if major >= 6 else "  <- too old, run: pip install -U pyinstaller")
    problems += 0 if major >= 6 else 1
except Exception:
    pass

print("\nProject files")
for rel in REQUIRED_FILES:
    ok = os.path.isfile(os.path.join(ROOT, rel))
    print(f"   {'ok     ' if ok else 'MISSING'} {rel}")
    problems += 0 if ok else 1
for rel in PRIVATE_FILES:
    ok = os.path.isfile(os.path.join(ROOT, rel))
    print(f"   {'ok     ' if ok else 'warning'} {rel}" + ("" if ok else "  (build_exe.bat copies it into the EXE folder; without it that feature will not work)"))

print("\n" + ("READY TO BUILD." if problems == 0 else f"{problems} PROBLEM(S) FOUND. Fix the MISSING lines, then run this again."))
sys.exit(1 if problems else 0)
