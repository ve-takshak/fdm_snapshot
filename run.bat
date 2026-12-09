@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First-time setup: creating virtual environment...
  python -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt
  .venv\Scripts\python -m playwright install chromium
)
echo Starting Snapshoting at http://127.0.0.1:5055
start "" http://127.0.0.1:5055
.venv\Scripts\python app.py
pause
