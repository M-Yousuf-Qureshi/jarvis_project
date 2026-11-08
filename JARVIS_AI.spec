# -*- mode: python ; coding: utf-8 -*-
# Build with:  python -m PyInstaller JARVIS_AI.spec --noconfirm --clean
# (build_exe.bat does this for you)

import os
from pathlib import Path
from PyInstaller.config import CONF
from PyInstaller.depend.analysis import get_bootstrap_modules
from PyInstaller.building.utils import compile_pymodule

from PyInstaller.utils.hooks import collect_all, collect_submodules

# True  = a black console window stays open so you can read errors (use for the first build)
# False = clean window with no console (use for the final build)
DEBUG_CONSOLE = False

datas, binaries, hiddenimports = [], [], []

# Packages that carry data files, DLLs or dynamic imports PyInstaller cannot see by itself
for pkg in (
    "google.genai",
    "google.auth",
    "google.oauth2",
    "grpc",
    "httpx",
    "pydantic",
    "certifi",
    "speech_recognition",
    "pyttsx3",
    "pywhatkit",
    "wikipedia",
    "bs4",
    "docx",
    "pypdf",
    "pyautogui",
    "pygetwindow",
    "pyscreeze",
    "pymsgbox",
    "pytweening",
):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as e:
        print(f"[spec warning] could not collect {pkg}: {e}")

# Your own modules/ folder
hiddenimports += collect_submodules("modules")

# Windows voice engine, screenshots, system info, .env loading, GUI
hiddenimports += [
    "pyttsx3.drivers",
    "pyttsx3.drivers.sapi5",
    "comtypes",
    "comtypes.client",
    "win32com",
    "win32com.client",
    "win32api",
    "pythoncom",
    "pywintypes",
    "psutil",
    "PIL",
    "PIL.Image",
    "dotenv",
    "requests",
    "tkinter",
]

a = Analysis(
    ['gui.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

# Recreate and validate bootstrap bytecode immediately before packaging.
# A successful Analysis/PYZ alone does not guarantee these files still exist.
bootstrap = []
for module_name, source, kind in get_bootstrap_modules():
    if kind == "PYMODULE":
        source = compile_pymodule(module_name, source, os.path.join(CONF["workpath"], "bootstrap"), 0)
    if not Path(source).is_file():
        raise RuntimeError(f"Required bootstrap file missing: {module_name}: {source}")
    bootstrap.append((module_name, source, kind))
pyz.dependencies = bootstrap

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='JARVIS_AI',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                 # UPX can corrupt Google DLLs and triggers antivirus warnings
    console=DEBUG_CONSOLE,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='JARVIS_AI',
)
