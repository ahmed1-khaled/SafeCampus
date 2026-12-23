@echo off
setlocal
cd /d "%~dp0"
set "MODE="
if /I "%~1"=="--demo" set "MODE=--demo"
where uv >nul 2>nul
if errorlevel 1 goto fallback
uv run --frozen --no-dev python run.py %MODE%
if errorlevel 1 goto fail
exit /b 0

:fallback
if exist ".venv\Scripts\python.exe" goto install
where py >nul 2>nul
if errorlevel 1 goto pythononly
py -3 -m venv .venv
if errorlevel 1 goto fail
goto install

:pythononly
where python >nul 2>nul
if errorlevel 1 goto missing
python -m venv .venv
if errorlevel 1 goto fail

:install
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail
".venv\Scripts\python.exe" run.py %MODE%
if errorlevel 1 goto fail
exit /b 0

:missing
echo Please install uv or Python 3.12, then run this file again.
:fail
echo Could not start SafeCampus. Check the message above and README.md.
pause
exit /b 1
