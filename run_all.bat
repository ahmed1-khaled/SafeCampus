@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3.11 -m venv .venv || py -3.12 -m venv .venv || goto fail
)
".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || goto fail
".venv\Scripts\python.exe" run_all.py %*
if errorlevel 1 goto fail
exit /b 0
:fail
echo Could not start SafeCampus. Read the message above.
pause
exit /b 1
