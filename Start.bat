@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3 -m venv .venv 2>nul || python -m venv .venv || (echo Install Python 3.11 or later from python.org, then try again. & pause & exit /b 1)
)
.venv\Scripts\python -c "import flask, requests, bs4, pandas, openpyxl, tldextract, ddgs, pypdf" 2>nul || .venv\Scripts\python -m pip install -r requirements.txt || (pause & exit /b 1)
if "%LISTINGFINDER_PORT%"=="" set LISTINGFINDER_PORT=8765
start "" /min cmd /c "timeout /t 4 /nobreak >nul & start http://127.0.0.1:%LISTINGFINDER_PORT%/"
.venv\Scripts\python server.py
pause
