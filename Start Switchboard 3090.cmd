@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONPATH="
set "PYTHONHOME="
set "SWITCHBOARD_PROFILE=3090"
set "SWITCHBOARD_VOICE_TEST=0"
if /i "%~1"=="talk" set "SWITCHBOARD_VOICE_TEST=1"
if not exist ".runtime\venv\Scripts\python.exe" goto missing
if not exist ".runtime\models\Drama3-P95\drama3-zhen-p95-Q4_K_S.gguf" goto missing
".runtime\venv\Scripts\python.exe" -u -X utf8 run.py --open
if not errorlevel 1 exit /b 0
echo See the message above and the logs in data\logs or voice-test-data\logs.
pause
exit /b 1
:missing
echo Run Setup 3090.cmd first. See NEW-PC.md.
pause
exit /b 1
