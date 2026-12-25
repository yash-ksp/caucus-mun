@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3.12 -m venv .venv
  if errorlevel 1 goto fail
)
.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-app.txt
if errorlevel 1 goto fail
echo Setup complete. Open Launch Conference Allocator.bat.
pause
exit /b 0
:fail
echo Setup failed. Check that Python 3.12 is installed and try again.
pause
exit /b 1
