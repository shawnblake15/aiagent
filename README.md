# Switchboard: a call centre whose callers are AI agents

**New Windows PC with the i9-14900K and RTX 3090** — [Start here](NEW-PC.md).
The new profile uses Cohere Transcribe 2 Nano, Qwen3.5 2B Abliterated and Drama 3 P95.
Run **Setup 3090.cmd** once, then open **Talk 3090.cmd** or **Start Switchboard 3090.cmd**.
The earlier launchers, offline bundle and performance measurements below describe the legacy setup.

Several agents phone your leads at the same time, talk like people, find out who is interested and hand those customers to your
specialists. Both speech engines run on this computer. Calls use the phone provider when configured.

## Talk to Maya and Ben on this RTX 3080

Double-click **Talk to Maya and Ben.cmd** to run a single conversation with VoxCPM2 on this PC.
The launcher opens [the voice test](http://localhost:8910/). Choose **Talk to Maya** or **Talk to Ben**
and allow microphone access. Use the arrow keys and OK on the remote to move and select.
Press **End chat** to switch voices or **Stop server** to free the GPU. Closing a tab ends that chat
and leaves the server running.

This test loads the small Qwen models on the GPU. When using Gemma, it keeps some of the model on the CPU to fit the 12 GB card.
It starts with a casual conversation prompt and separate local history in `voice-test-data`.
Audio recording, outbound phone service and LAN access are off. The regular dashboard and its
agents keep their own settings. Stop the test before launching the full dashboard on this GPU.

## Choose the local brain

**Huihui Qwen3 4B Instruct 2507** is selected on this PC and in the 3090 folder. If you need more
free GPU memory, use **Stop server** on the voice page and then double-click **Talk with Qwen 2B.cmd**.
The regular launcher returns to 4B after you stop the 2B session.

The dashboard and the microphone test read `LLM_MODEL` from `.env`. Stop the app before switching.
The voice test shows the model name at the top. For the dashboard, check **Settings → This machine**.
You can choose a preset, or use the full path to a compatible GGUF file.

| Setting | Local model | Download size |
|---|---|---:|
| `LLM_MODEL=qwen2b` | [Huihui Qwen3.5 2B abliterated, Q4_K_M](https://huggingface.co/mradermacher/Huihui-Qwen3.5-2B-abliterated-GGUF/blob/main/Huihui-Qwen3.5-2B-abliterated.Q4_K_M.gguf) | 1.27 GB |
| `LLM_MODEL=qwen4b` | [Huihui Qwen3 4B Instruct 2507 abliterated, Q4_K_M](https://huggingface.co/mradermacher/Huihui-Qwen3-4B-Instruct-2507-abliterated-GGUF/blob/main/Huihui-Qwen3-4B-Instruct-2507-abliterated.Q4_K_M.gguf) | 2.50 GB |
| `LLM_MODEL=gemma` | Original Gemma 4 E4B, Q5_K_M | 5.48 GB |

To try a different installed model once, use `powershell -ExecutionPolicy Bypass -File start.ps1 -Brain gemma`
or `& ".\Talk to Maya and Ben.cmd" gemma`. Substitute `qwen2b` or `qwen4b` as needed. Without a selection,
Switchboard falls back to Gemma. Preset files live in the runtime's `models` folder.

Both Qwen versions are community modifications intended to reduce refusals. The call controls for AI identity,
opt-outs and transfers still apply. Check answers about prices, guarantees and callbacks with practice leads.
If the weekday in a callback note conflicts with the proposed date, the dashboard keeps the requested
time for review and leaves the callback unscheduled.

### Local speed check

| RTX 3080 configuration | Median time to first speakable phrase, single request | Median with eight concurrent requests |
|---|---:|---:|
| Huihui Qwen3 4B, GPU | 63 ms | 188 ms |
| Huihui Qwen3.5 2B, GPU | 75 ms | 414 ms |
| Original Gemma 4 E4B, partial GPU offload | 835 ms | Untested |

These are language model measurements. The single-request test used ten sample lead questions
after prompt warmup. The concurrent test used three batches of eight text requests.
In a separate microphone simulation with 4B and VoxCPM2, Maya and Ben began replying about
0.7 seconds after the simulated caller stopped. Those two examples include listening and speech
generation. Live timing varies with the caller, the reply and other programs on the GPU.

## Legacy VoxCPM2 offline bundle

The offline `Switchboard-3090` folder includes [VoxCPM2](https://huggingface.co/openbmb/VoxCPM2).
Copy the whole folder to the other Windows PC and double-click **Start Switchboard.cmd**.
It starts with a fresh database and eight lines. No download or account is needed for speech.

Jessica uses **Maya** and Marcus uses **Ben** on a fresh VoxCPM2 installation. Both voices were
designed locally. [Hear Maya and Ben](samples/maya-and-ben.wav) or listen to
[Maya's opening](samples/maya-opening.wav) and [Ben's sample conversation](samples/ben-exchange.wav).
[Compare the same correction](samples/conversation-comparison.wav) in order
Nora on Spero-1, Maya on VoxCPM2, Owen on Spero-1, Ben on VoxCPM2.
[Listen through the phone codec](samples/conversation-phone.wav) for the same comparison at 8 kHz.
The recordings are selected takes. Speech varies between runs.

If you already have a working Switchboard installation, you can add VoxCPM2 to it instead.
Run the following in PowerShell from the project folder. The first line downloads about 5 GB of
verified files once. The second starts the app offline with the new speech engine.

```powershell
& D:\aiagent-runtime\venv\Scripts\python.exe install-voice.py
powershell -ExecutionPolicy Bypass -File start.ps1 -Conversational
```

Existing agents keep their voice names. Open **Settings** to check that VoxCPM2 is running.
In **Agents**, listen to the introduction and the sample conversation. Try a practice call before
increasing the line count. A short clip only tests the voice. Live calls share GPU time and memory
with the language model. A 24 GB card alone cannot guarantee 15 smooth calls.

In a speech-only test on an RTX 3080, VoxCPM2 generated 93 replies with no fallback.
For eight batches of eight simultaneous requests, the median time to the first playable
audio was 376 ms. This excludes speech recognition, Gemma's response time and phone delays.
The full app test used partial GPU offload for Gemma on the 3080. The RTX 3090 is untested.

The project launcher without `-Conversational` still uses Spero-1 by default on the original PC.
You can also set `VOICE_ENGINE=voxcpm2` in `.env` to keep the choice between launches.
The GPU engines share the 24 kHz playback path and Phonon backup. If VoxCPM2 is unavailable,
live calls can use the backup and the editor reports an unavailable preview.

## Start the original installation

```powershell
powershell -ExecutionPolicy Bypass -File start.ps1
```

The page opens at http://localhost:8000. The models need about half a minute to load; until then the page says so.
Close the window or press Ctrl+C to stop; running calls are ended politely.

- **Hear an agent**: press *Talk to an agent*, allow the microphone, use headphones.
- **See a full floor**: start a campaign with *practice customers*. They are played by the same computer; nobody is phoned.
- **Specialists on other computers**: start with `-Lan`. The page shows the address; every specialist gets a login under Settings.

## Spero-1 voice samples

[Compare the old and new voices](samples/voice-comparison.wav) on the same short line. The order is Nora Classic,
Nora, Owen Classic, Owen. [Hear the new introductions over a simulated phone line](samples/phone-openings.wav)
in the order Nora, Owen, Lena. The phone sample uses the app's 8 kHz μ-law encoder and decoder.

Hear the opening line from [Nora](samples/nora-opening.wav), [Owen](samples/owen-opening.wav) or
[Lena](samples/lena-opening.wav). Listen to [Nora correct a date](samples/nora-correction.wav) or hear
[Owen read a price](samples/owen-price.wav). These clips use the same local speech service as a call.
The openings use the included scripts and an example customer. The other lines were supplied for the listening test.
Delivery varies between takes.

[Listen to the reply to a missed callback](samples/nora-missed-call.wav). In this local eight-call test the
customer said they'd already called twice. The agent generated its own reply. The recording includes the wait
before the agent started speaking. No phone numbers were dialed.

Open **Agents**, select the agent and choose **Change how they sound**. Select a voice to hear the agent's
own introduction with Maria Lopez as the sample customer. Choose **Save for new calls** to keep a change.
Jessica and Marcus use Nora and Owen on a fresh Spero-1 installation. Existing agents assigned to Nora or Owen get
the new sound automatically. Choose **Nora Classic** or **Owen Classic** to restore the previous sound.

Nora, Owen, Lena, Ava and Eli use different examples for a greeting, a gentle reply and ordinary conversation.
Each example guides the speech model without playing on the line. The next sentence follows the sound
of the previous one. Everything runs offline. A CPU fallback can sound different.

## Listen to a practice call

[Hear the full-quality sample](samples/practice-call.wav) or [hear the same call through the phone codec](samples/phone-preview.wav).
Both sides are synthetic. This earlier recording uses Hadley at its natural pace. The caller corrects a monthly bill, asks what
the agent remembers, requests slower speech and agrees on a callback. [Hear Miles read a reference number](samples/miles-reference.wav).
The browser receives 24 kHz audio. The phone preview uses the same 8 kHz μ-law conversion as the Twilio connection.
Real handsets and network conditions can change the sound further.

In **Agents**, choose a voice and adjust its pace, pauses, listening sounds and hesitations. A caller can ask the agent
to slow down, speak faster, speak up or lower their voice. That preference lasts for that call only. At the default
pace the agent follows sustained changes in the caller's speed a little. A brisk voice eases back to normal
speed for long numbers, times and email addresses.

## What the agent remembers

The app keeps the full conversation for each call, including what the customer and a human specialist said during a handover.
The model receives the conversation verbatim while it fits. For longer calls it sees recent dialogue and relevant quotes
from earlier in the call, plus the opening when space permits. Corrected details take priority. The available space grows
when fewer lines are active. This uses the local model and existing call transcript, with no extra recording required.
Speech recognition, retrieval and the model can still make mistakes. Confirm critical details with the customer.
On a later call the agent still uses the lead's saved notes and previous summary.

## What the agents do

- Notice when somebody is done and when they are only thinking, murmur "mm-hm" while they listen, breathe, hesitate now and then,
  let themselves be interrupted, and understand a soft "mm-hmm" as an answer.
- Follow the instructions of the agent and the rules of your company, and use only the facts you gave them. Sentences with invented
  prices, dates or promises are stopped before they are spoken.
- Say that they are an AI as soon as somebody asks. In real phone calls the opening line says it too (Settings).
- Offer a specialist when somebody is interested, keep them company while the desk rings, and introduce them. If nobody is free, they
  agree on a call back.
- Take "stop calling me" for what it is: an apology, the do-not-call list, goodbye. The number is never dialled again.
- Recognise answering machines and numbers out of service.

## Real phone calls

Copy `.env.example` to `.env`, fill in the Twilio lines and start again. Another provider needs one class in `app/telephony.py`.

**The law is on you.** In the US a call with an AI voice counts as an artificial voice: it needs the person's written consent for
sales, the caller's name and a way to opt out, and respect for do-not-call lists and calling hours. The EU asks for a notice that it
is an AI. The app helps (consent notes, calling hours in the lead's own time, a limit of calls per day, the opening line, the
do-not-call list), but it can't decide whether you may call somebody. Recording is off until you switch it on; many places require
telling people first.

## Inside

| Job | Model | Runs on |
|---|---|---|
| Is somebody speaking? | Silero VAD v5 | processor |
| What did they say, and are they done? | Parakeet TDT 0.6B v3, Smart Turn v3.2 | processor |
| What to say | Huihui Qwen3.5 2B, Qwen3 4B or Gemma 4 E4B on llama.cpp | graphics card, with optional CPU offload |
| The voice | VoxCPM2 or Spero-1 with Phonon 31M as backup | graphics card and processor |

`run.py` starts and watches everything. `app/pipeline.py` is one conversation, `app/memory.py` selects earlier dialogue for
long calls and wrap-up notes, `app/ear.py` listening and turn-taking, `app/mouth.py`
speaking, `app/coach.py` what a good caller does in typical moments, `app/honesty.py` what may never be said, `app/calls.py` the
floor with campaigns and handovers, `app/server.py` the page and its interface, `app/static/` the dashboard. The data is in `data/`
(one SQLite file and the recordings). Models and the Python environment are in `D:\aiagent-runtime`.

Tests: `D:\aiagent-runtime\venv\Scripts\python.exe -m pytest` (they use a folder of their own, no graphics card needed).

Calls go first on the graphics card, so a browser or a render in the background doesn't slow them down (that program gets slower
instead). What it can't give back is memory: if the page says the graphics memory is nearly full, close something, or answers get slower.

If calls pause and the page says something is starting again, the graphics card had a fault: reset overclocking to the defaults and
update its driver. Licenses of the models and other material are in `NOTICE`; keep that file when you pass the app on.
