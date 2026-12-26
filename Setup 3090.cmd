@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PY=.runtime\venv\Scripts\python.exe"
echo Installing Switchboard for the i9-14900K and RTX 3090. Allow 40 GB free on this drive.
echo Built with Fish Audio. Read the Drama 3 license in NEW-PC.md before use.
if exist "%PY%" goto dependencies
py -3.12 -m venv ".runtime\venv"
if errorlevel 1 goto python
:dependencies
"%PY%" -c "import sys; sys.exit(0 if sys.version_info[:2] == (3,12) and sys.maxsize > 2**32 else 1)"
if errorlevel 1 goto python
"%PY%" -m pip install --disable-pip-version-check -r requirements-3090.txt
if errorlevel 1 goto failed
"%PY%" -u -m tools.install_3090
if errorlevel 1 goto failed
echo Installed. Open Talk 3090.cmd or Start Switchboard 3090.cmd.
pause
exit /b 0
:python
echo Install Python 3.12 x64 with the Windows py launcher. See NEW-PC.md.
:failed
echo Setup did not finish. Resolve the message above and run Setup 3090.cmd again.
pause
exit /b 1
