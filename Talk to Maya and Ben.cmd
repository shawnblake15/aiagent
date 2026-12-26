@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "SWITCHBOARD_VOICE_TEST=1"
for %%B in (qwen2b qwen4b gemma) do if /i "%~1"=="%%B" set "LLM_MODEL=%%B"
if not defined AIAGENT_RUNTIME set "AIAGENT_RUNTIME=D:\aiagent-runtime"
echo Opening the local voice test. Stop it on the page or press Ctrl+C here.
"%AIAGENT_RUNTIME%\venv\Scripts\python.exe" -u -X utf8 run.py --open
if errorlevel 1 pause
