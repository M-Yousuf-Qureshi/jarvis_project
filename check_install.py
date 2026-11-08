"""
Run from the jarvis_project folder:   python check_install.py
Checks that main.py, modules/email_tasks.py and modules/proactive.py are the NEW versions.
It only reads the files (nothing is imported or started), so it is safe to run any time.
"""
import os
import py_compile
import re

ROOT = os.path.dirname(os.path.abspath(__file__))

REQUIRED = {
    os.path.join("modules", "email_tasks.py"): [
        "fetch_emails", "mark_email", "send_reply", "is_noreply_address", "read_unread_emails", "send_email",
    ],
    os.path.join("modules", "proactive.py"): [
        "start_proactive_watcher", "parse_scheduled_message", "is_schedule_command", "process_proactive_command",
    ],
    "main.py": [
        "handle_inbox_flow", "handle_schedule_message", "is_inbox_command", "is_document_command",
    ],
}

all_ok = True
for rel_path, names in REQUIRED.items():
    path = os.path.join(ROOT, rel_path)
    print(f"\n{rel_path}")
    if not os.path.isfile(path):
        print("   MISSING: file not found here. Put it at:", path)
        all_ok = False
        continue

    try:
        py_compile.compile(path, doraise=True)
        print("   syntax: OK")
    except py_compile.PyCompileError as e:
        print("   syntax: ERROR ->", str(e).strip().splitlines()[-1])
        all_ok = False

    source = open(path, encoding="utf-8", errors="replace").read()
    missing = [n for n in names if not re.search(rf"^(?:def {n}\b|{n}\s*=)", source, re.M)]
    if missing:
        print("   OLD VERSION: these functions are missing ->", ", ".join(missing))
        all_ok = False
    else:
        print("   functions: OK (new version)")

print("\n" + ("ALL GOOD. Restart JARVIS." if all_ok else
      "PROBLEMS FOUND. Re-paste the file(s) marked above, save them (Ctrl+S), then run this again."))
