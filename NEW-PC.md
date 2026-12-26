# Move Switchboard to the new PC

The repository contains the dashboard, calling code, synthetic voice examples, model
adapters and installers. The 3090 configuration awaits its first end-to-end run.
The models download on the destination PC. No files from the old D drive are required.

| Component | Selected model | Device |
| --- | --- | --- |
| Recognition | [Cohere Transcribe 2 Nano](https://huggingface.co/no1s-aip-hf/cohere-transcribe-2.0-nano-onnx), English verbatim, FP32 encoder and INT8 decoder | Intel Core i9-14900K |
| Brain | [Huihui Qwen3.5 2B Abliterated](https://huggingface.co/mradermacher/Huihui-Qwen3.5-2B-abliterated-GGUF), Q4_K_M with llama.cpp | RTX 3090 |
| Voice | [Drama 3 zh/en P95](https://huggingface.co/CWTchen/drama-3-zhen-p95-GGUF), Q4_K_S with audio.cpp, synthetic Maya and Ben references | RTX 3090 |

## First installation

1. Use Windows x64 with a current NVIDIA driver, the [Microsoft Visual C++ x64 runtime](https://aka.ms/vs/17/release/vc_redist.x64.exe)
   and [Python 3.12 x64](https://www.python.org/downloads/release/python-31210/) with the Windows
   `py` launcher. Allow about 40 GB free on an SSD. Use a short local folder path.
2. Sign into GitHub with access to the private repository. Clone it once with
   `git clone https://github.com/shawnblake15/aiagent.git`. If you already cloned it,
   run `git pull --ff-only` from that folder. Open the project folder in Codex.
3. Read the license below. Double-click **Setup 3090.cmd** with internet access.
   It creates `.runtime` here, installs Python packages, and downloads the models,
   CUDA helpers, Silero VAD, Smart Turn and Phonon backup. The large files use
   pinned revisions and hashes. Rerun setup to resume interrupted model downloads.
4. Open **Talk 3090.cmd** for [Maya and Ben](http://localhost:8910/). Allow the
   microphone and wait for the models. This mode disables telephony, LAN and audio
   recording. Its chat history stays in `voice-test-data`. Stop the server before
   loading the dashboard so both processes don't compete for VRAM.
5. Open **Start Switchboard 3090.cmd** for the [dashboard](http://localhost:8000/).
   In **Settings → This machine**, check all three model names, GPU memory and backup
   sentence count. Fresh agents Jessica and Marcus use Maya and Ben respectively.
   Try a practice call and check the transcript, first reply, interruptions and voice.
   Start with one line. Drama queues requests in a single session. Increase `MAX_CALLS`
   in the local `.env` only after measuring latency and memory.

The launchers set `SWITCHBOARD_PROFILE=3090`. See `app/config.py` and
`tools/install_3090.py`. Dependency pins are in `requirements-3090.txt`.
Inspect `data/logs/brain.log` and `data/logs/voice.log` for startup problems,
or the corresponding files under `voice-test-data/logs` for the microphone test.
The first run needs verification on this hardware. No line capacity or timing is guaranteed.

## Phone calls

The dashboard includes lead import, campaigns, call history, callbacks, specialist
handovers, the do-not-call list and Twilio media streaming. A new clone starts with
an empty customer database. Existing opt-outs and customer history stay on the old
PC. Transfer any needed records securely and reconcile suppression lists before
using real leads. Update the demo campaigns and company details before dialing.

For actual calls, copy `.env.example` to `.env` if it doesn't exist, then set
`TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER` and `PUBLIC_URL`
privately. Use a public HTTPS endpoint that routes the Twilio callbacks and WebSocket
to the local app on port 8000. Keep the owner dashboard local. Restart the app.
No credentials are needed for microphone or practice calls.

## Voice license

Built with Fish Audio. Review the [Fish Audio Community License](https://huggingface.co/CWTchen/drama-3-zhen-p95-GGUF/blob/main/LICENSE)
before installation and commercial use. The community commercial grant requires
less than USD 500,000 in trailing 12-month gross revenue including affiliates.
The license also addresses third-party deployments, hosted services, consent and
impersonation. Check whether a separate license is needed before using it for work.
