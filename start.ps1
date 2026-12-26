# Starts the call centre and opens the dashboard. Everything else (language model, voices, database) is started and
# watched by run.py; close this window or press Ctrl+C to stop it all.
#   powershell -ExecutionPolicy Bypass -File start.ps1          for this computer only
#   powershell -ExecutionPolicy Bypass -File start.ps1 -Lan     also for specialists on other computers (HTTPS, port 8443)
param([switch]$Lan, [switch]$Conversational, [ValidateSet("qwen2b", "qwen4b", "gemma")][string]$Brain)

$RT = if ($env:AIAGENT_RUNTIME) { $env:AIAGENT_RUNTIME } else { "D:\aiagent-runtime" }
$env:AIAGENT_RUNTIME = $RT
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUNBUFFERED = "1"         # show messages immediately
if ($Lan) { $env:LAN_PORT = "8443" }
if ($Conversational) { $env:VOICE_ENGINE = "voxcpm2" }
if ($Brain) { $env:LLM_MODEL = $Brain }

& "$RT\venv\Scripts\python.exe" "$PSScriptRoot\run.py" --open
exit $LASTEXITCODE
