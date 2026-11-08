"""Check packaged bootstrap files and launch the HUD without voice/network actions."""
import json
from pathlib import Path
import subprocess
import sys
import uuid

from PyInstaller.archive.readers import CArchiveReader

root = Path(__file__).resolve().parent
exe = root / "dist" / "JARVIS_AI" / "JARVIS_AI.exe"
archive = CArchiveReader(str(exe))
required = {"struct", "pyimod01_archive", "pyimod02_importers", "pyimod03_ctypes", "pyimod04_pywin32", "pyiboot01_bootstrap"}
missing = required - set(archive.toc)
if missing:
    raise SystemExit(f"BUILD INVALID: missing bootstrap modules: {sorted(missing)}")
print("Bootstrap archive verified.", flush=True)
result = root / "build" / f"startup-{uuid.uuid4().hex}.json"
process = subprocess.run([str(exe), "--smoke-test", str(result)], cwd=exe.parent,
                         timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
if process.returncode or not result.exists():
    raise SystemExit(f"BUILD INVALID: HUD startup failed (exit {process.returncode}). See {result}")
data = json.loads(result.read_text(encoding="utf-8"))
if not data.get("ok"):
    raise SystemExit(f"BUILD INVALID: {data.get('error')}")
print("Packaged EXE launched and HUD initialized successfully.")
