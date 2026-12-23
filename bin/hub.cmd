@echo off
rem The Hub on Windows: bin\hub.cmd demo. It finds Python 3.12 or newer and installs nothing. bin/hub is the same for Linux.
setlocal
rem Without this the install manager of Python would download one without asking.
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "HUB_PYTHON="
for %%P in ("py -3" "python" "python3") do if not defined HUB_PYTHON (
  %%~P -c "import sys; sys.exit(sys.version_info < (3, 12))" >nul 2>nul && set "HUB_PYTHON=%%~P"
)
if not defined HUB_PYTHON (
  echo The Hub needs Python 3.12 or newer: https://www.python.org/downloads/windows/ 1>&2
  exit /b 1
)
rem The demo runs without the packages and settings of the person who starts it: it reads nothing of theirs.
set "HUB_FLAGS="
if /i "%~1"=="demo" set "HUB_FLAGS=-s -E"
rem This file ends before Python starts, by a jump to nowhere. Otherwise Ctrl+C would ask "Terminate batch job (Y/N)?".
endlocal & goto #_nowhere_# 2>nul || %HUB_PYTHON% -X utf8 %HUB_FLAGS% "%~dp0start.py" %*
