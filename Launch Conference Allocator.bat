@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Run setup first: py -3.12 -m venv .venv
  echo Then: .venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-app.txt
  pause
  exit /b 1
)
.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1 --browser.gatherUsageStats false
pause
