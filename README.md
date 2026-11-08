# JARVIS for Windows

A Python 3.12 desktop assistant with voice and typed commands. It can answer local system questions, manage reminders, launch websites, and use Gemini for general questions.

## Run from source

In PowerShell:

```powershell
py -3.12 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit your local `.env` for Gemini and optional Gmail/WhatsApp settings. Enter `MY_PHONE` with a country code. Add contacts through the assistant; `contacts.json` stays local.

```powershell
.\venv\Scripts\python.exe -m unittest test_regressions -v
.\venv\Scripts\python.exe gui.py
```

Say “Jarvis, what is the date?” or type a command in the HUD.

## Build the EXE

Activate the virtual environment, then run `build_exe.bat`. Run `dist\JARVIS_AI\JARVIS_AI.exe`. Keep the entire build directory private: the build script copies local credentials and saved data into it.
