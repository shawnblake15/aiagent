"""Paths and settings. Everything heavy (models, venv, caches) lives on the runtime drive."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(only=None):
    """Minimal .env loader (KEY=VALUE lines), so no extra dependency is needed."""
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            if only is None or k.strip() in only:
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


PROFILE_3090 = os.environ.get("SWITCHBOARD_PROFILE") == "3090"
if PROFILE_3090:
    # Both the dashboard and the isolated microphone test use the same three models.
    # The voice worker inherits this profile. Never depend on the old PC's D: drive.
    os.environ.update(AIAGENT_RUNTIME=str(ROOT / ".runtime"), STT_ENGINE="cohere-nano",
                      LLM_MODEL="qwen2b", VOICE_ENGINE="drama3", HF_HUB_OFFLINE="1",
                      LLAMA_SERVER=str(ROOT / ".runtime" / "llama124" / "llama-server.exe"),
                      LLM_URL="http://127.0.0.1:8081/v1/chat/completions")

VOICE_TEST = os.environ.get("SWITCHBOARD_VOICE_TEST") == "1"
if VOICE_TEST:
    # Isolate the microphone test, its helpers and its transcripts from the call centre.
    _load_dotenv(only={"LLM_MODEL"})
    os.environ.update(
        AIAGENT_DATA=str(ROOT / "voice-test-data"), VOICE_ENGINE="drama3" if PROFILE_3090 else "voxcpm2", MAX_CALLS="1",
        HTTP_PORT="8910", VOICE_PORT="8914" if PROFILE_3090 else "8913", LAN_PORT="0", LLM_CONTEXT="15360",
        LLM_URL="http://127.0.0.1:8911/v1/chat/completions", HF_HUB_OFFLINE="1",
        PHONE_PROVIDER="twilio", TWILIO_ACCOUNT_SID="", TWILIO_AUTH_TOKEN="", TWILIO_FROM_NUMBER="", PUBLIC_URL="",
    )
else:
    _load_dotenv()

DATA_DIR = Path(os.environ.get("AIAGENT_DATA", ROOT / "data"))
STATIC_DIR = ROOT / "app" / "static"
ASSETS_DIR = ROOT / "app" / "assets"
RECORDINGS_DIR = DATA_DIR / "recordings"
DB_PATH = DATA_DIR / "callcenter.db"

RUNTIME = Path(os.environ.get("AIAGENT_RUNTIME", r"D:\aiagent-runtime"))
os.environ.setdefault("HF_HOME", str(RUNTIME / "cache" / "hf"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")       # everything runs on this computer; never ask the internet for a model
MODELS_DIR = RUNTIME / "models"
VAD_MODEL = MODELS_DIR / "silero_vad.onnx"
TURN_MODEL = MODELS_DIR / "smart-turn-v3.2-cpu.onnx"
STT_ENGINE = os.environ.get("STT_ENGINE", "parakeet").strip().lower()
STT_LABELS = {"parakeet": "Parakeet TDT 0.6B v3", "cohere-nano": "Cohere Transcribe 2 Nano"}
if STT_ENGINE not in STT_LABELS:
    raise ValueError("STT_ENGINE must be parakeet or cohere-nano")
STT_DIR = MODELS_DIR / ("cohere-transcribe-2-nano" if STT_ENGINE == "cohere-nano" else "parakeet-int8")

GEMMA = "gemma-4-E4B-it-Q5_K_M.gguf"
HUIHUI_2B = "Huihui-Qwen3.5-2B-abliterated.Q4_K_M.gguf"
HUIHUI_4B = "Huihui-Qwen3-4B-Instruct-2507-abliterated.Q4_K_M.gguf"
LLM_LABELS = {GEMMA: "Gemma 4 E4B", HUIHUI_2B: "Qwen3.5 2B · Huihui", HUIHUI_4B: "Qwen3 4B · Huihui"}
LLM_PRESETS = {"gemma": GEMMA, "qwen2b": HUIHUI_2B, "qwen4b": HUIHUI_4B}


def model_path(choice):
    """A preset follows AIAGENT_RUNTIME. Absolute and custom paths keep their previous meaning."""
    preset = LLM_PRESETS.get(choice.lower())
    return MODELS_DIR / preset if preset else Path(choice)


LLM_MODEL = model_path(os.environ.get("LLM_MODEL") or "gemma")
LLAMA_SERVER = Path(os.environ.get("LLAMA_SERVER", RUNTIME / "llama124" / "llama-server.exe"))
# Small batches keep other calls talking while one reads its instructions. A few checkpoints per call mean a changed
# last line doesn't make the model read the whole conversation again.
LLM_FLAGS = os.environ.get("LLM_FLAGS", "-ctxcp 4 -cms 0 --cache-ram 0 -fit off -b 512 -ub 512").split()
LOG_DIR = DATA_DIR / "logs"
SPERO_DIR = MODELS_DIR / "spero-1"
VOX_DIR = MODELS_DIR / "VoxCPM2"
VOICE_ENGINE = os.environ.get("VOICE_ENGINE", "spero").strip().lower()
VOICE_LABELS = {"spero": "Spero-1", "voxcpm2": "VoxCPM2", "drama3": "Drama 3 P95"}
if VOICE_ENGINE not in VOICE_LABELS:
    raise ValueError("VOICE_ENGINE must be spero, voxcpm2 or drama3")
PHONON_DIR = MODELS_DIR / "phonon"
PROMPTS_DIR = RUNTIME / "cache" / "prompts"        # what the language model knows after reading the instructions of an agent

# Separate ports keep a manually started helper from answering another engine's auditions.
VOICE_PORT = int(os.environ.get("VOICE_PORT", {"spero": "8082", "voxcpm2": "8083", "drama3": "8084"}[VOICE_ENGINE]))
LLM_URL = os.environ.get("LLM_URL", "http://127.0.0.1:8081/v1/chat/completions")

# Capacity. The language model gets MAX_CALLS + 4 slots: one per call (so every call keeps its own prompt cache), one for
# notes and summaries, two shared by practice customers, and one for scoring, which must not wait for any of them.
MAX_CALLS = max(1, min(int(os.environ.get("MAX_CALLS", "1" if VOICE_ENGINE == "drama3" else "8")), 40))
LLM_CONTEXT = int(os.environ.get("LLM_CONTEXT", 2560 * (MAX_CALLS + 4)))
SLOT_ANALYSIS = MAX_CALLS
SLOTS_PRACTICE = (MAX_CALLS + 1, MAX_CALLS + 2)
SLOT_SCORE = MAX_CALLS + 3


def call_context(live=0):
    """The server uses a unified KV cache. Leave room for analysis and practice, and share the rest among live calls."""
    share = LLM_CONTEXT // (MAX_CALLS + 4)
    return min(8192, (LLM_CONTEXT - 4 * share) // max(1, live))

# Web access. HTTP on localhost is the owner's console. The optional HTTPS port is for the retention team on
# other computers (browsers only allow microphones over HTTPS), and always needs a login.
HTTP_PORT = int(os.environ.get("HTTP_PORT", "8000"))
LAN_PORT = int(os.environ.get("LAN_PORT", "0"))  # 0 = off; start.ps1 -Lan sets 8443

# Telephony. Which provider places real calls, and its credentials (see app/telephony.py).
PHONE_PROVIDER = os.environ.get("PHONE_PROVIDER", "twilio")
TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM_NUMBER = os.environ.get("TWILIO_FROM_NUMBER", "")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")  # e.g. https://xyz.trycloudflare.com
