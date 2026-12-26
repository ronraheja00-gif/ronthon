@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python is missing. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
if not exist .venv\ready (
  echo First start: installing. This takes a few minutes.
  py -3 -m venv .venv || goto :fail
  .venv\Scripts\python -m pip install -q -r requirements.txt || goto :fail
  .venv\Scripts\python -m playwright install chromium || goto :fail
  echo ok> .venv\ready
)
.venv\Scripts\python -m ronthon signin
if errorlevel 1 (
  pause
  exit /b 1
)
.venv\Scripts\python -m ronthon
pause
exit /b 0
:fail
echo Installation failed. Read the message above, then run this file again.
pause
exit /b 1
