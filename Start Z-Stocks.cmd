@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto install
where py >nul 2>nul
if errorlevel 1 goto python
py -3 -m venv .venv || goto failed
goto install
:python
python -m venv .venv || goto failed
:install
if exist ".venv\installed" goto launch
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
echo ready>".venv\installed"
:launch
".venv\Scripts\python.exe" app.py --open || goto failed
exit /b 0
:failed
echo Check Python 3.10 or newer is installed, the folder is writable and the first run has internet access.
pause
exit /b 1
