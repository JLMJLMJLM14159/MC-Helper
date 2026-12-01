@echo off
title MC Helper owner tools
cd /d "%~dp0"
set "PY="
if exist "python\python.exe" set "PY=python\python.exe"
if not defined PY (py -3 -c "import sys" >nul 2>nul && set "PY=py -3")
if not defined PY (python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul && set "PY=python")
if not defined PY (
  echo Python was not found.
  echo.
  echo Download the "Windows embeddable package (64-bit)" for Python 3.12 from
  echo   https://www.python.org/downloads/windows/
  echo and unzip it into the "python" folder next to this file, so that
  echo   python\python.exe
  echo exists. No installer or admin rights needed.
  pause
  exit /b 1
)
%PY% app\owner_tools.py %*
pause
