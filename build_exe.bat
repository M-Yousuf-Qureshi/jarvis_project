@echo off
setlocal
cd /d "%~dp0"
echo ===== JARVIS EXE build =====

python check_build_env.py
if errorlevel 1 (
    echo.
    echo Fix the problems above, then run build_exe.bat again.
    pause
    exit /b 1
)

set "PYINSTALLER_STRICT_COLLECT_MODE=1"
python -m PyInstaller JARVIS_AI.spec --noconfirm --clean
if errorlevel 1 (
    echo.
    echo BUILD FAILED. Copy the last 30 lines above and send them to Claude.
    pause
    exit /b 1
)

set "OUT=dist\JARVIS_AI"
set "INT=%OUT%\_internal"
if not exist "%INT%" set "INT=%OUT%"

echo.
echo Copying your private files and saved data into the program folder...
for %%F in (.env service_account.json jarvis_lists.json jarvis_reminders.json jarvis_scheduled.json jarvis_settings.json jarvis_memory.db contacts.json jarvis_prayer.json) do (
    if exist "%%F" (
        copy /Y "%%F" "%INT%\" >nul
        echo    copied %%F
    )
)
rem Some libraries look for credentials in the folder the EXE is started from, so keep a copy there too.
for %%F in (.env service_account.json) do (
    if exist "%%F" copy /Y "%%F" "%OUT%\" >nul
)

echo.
python verify_build.py
if errorlevel 1 (
    echo BUILD VERIFICATION FAILED. Do not use this EXE.
    exit /b 1
)

echo DONE.  Start it with:  %OUT%\JARVIS_AI.exe
echo (Do not share the %OUT% folder: it now contains your passwords.)
pause

