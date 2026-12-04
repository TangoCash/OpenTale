@echo off
REM ===========================================
REM Start script for OpenTale (Windows)
REM Creates .venv if needed, installs dependencies when requirements.txt
REM changed, starts the web app and opens it in the browser.
REM Extra arguments are passed on, e.g.:  start.bat --port 8080
REM ===========================================
setlocal

REM Run from the folder this script is in (also when started from elsewhere).
cd /d "%~dp0"

set "VENV_PY=.venv\Scripts\python.exe"
set "REQ_STAMP=.venv\requirements.installed"

if exist "%VENV_PY%" goto install

REM ---- Find Python 3.10+ (prefer the "py" launcher) ----
set "PYTHON="
where py >nul 2>&1 && py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PYTHON=py -3"
if not defined PYTHON (
    where python >nul 2>&1 && python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PYTHON=python"
)
if not defined PYTHON goto no_python

echo Creating virtual environment...
%PYTHON% -m venv .venv
if errorlevel 1 goto venv_failed

:install
REM ---- Install dependencies only when requirements.txt changed ----
fc /b requirements.txt "%REQ_STAMP%" >nul 2>&1
if not errorlevel 1 goto run

echo Installing dependencies...
"%VENV_PY%" -m pip install --upgrade pip -q
"%VENV_PY%" -m pip install -r requirements.txt
if errorlevel 1 goto install_failed
copy /y requirements.txt "%REQ_STAMP%" >nul

:run
echo Starting OpenTale...
"%VENV_PY%" web_app.py --open %*
set "EXIT_CODE=%errorlevel%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo OpenTale stopped with error code %EXIT_CODE%.
)
pause
exit /b %EXIT_CODE%

:no_python
echo Python 3.10 or newer was not found.
echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
pause
exit /b 1

:venv_failed
echo Failed to create the virtual environment.
pause
exit /b 1

:install_failed
echo Failed to install dependencies. Check the messages above.
pause
exit /b 1
