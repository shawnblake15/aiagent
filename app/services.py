"""The two helpers that use the graphics card, each in its own process: the language model (llama-server) and the natural
voice. If one dies or hangs, only that one is restarted, and calls live through it: the clear voice takes over at once, and
the agent buys a few seconds while the model comes back.
"""
import asyncio
import ctypes
import os
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

import httpx

from . import config, gpu

LLM_BASE = config.LLM_URL.split("/v1/")[0]
LLM_PORT = LLM_BASE.rsplit(":", 1)[1]
PROMPTS = config.PROMPTS_DIR / LLM_PORT


def llm_command():
    slots = config.MAX_CALLS + 4
    # The smaller Qwen models fit alongside VoxCPM2. Gemma needs partial offload on the 3080.
    small = config.LLM_MODEL.name in (config.HUIHUI_2B, config.HUIHUI_4B)
    layers = "24" if config.VOICE_TEST and not small else "99"
    return [str(config.LLAMA_SERVER), "-m", str(config.LLM_MODEL), "-ngl", layers, "-c", str(config.LLM_CONTEXT), "-np", str(slots), "-kvu",
            "-ctk", "q8_0", "-ctv", "q8_0", "-fa", "on", *config.LLM_FLAGS, "--reasoning", "off", "--reasoning-budget", "0",
            "--slot-save-path", str(PROMPTS), "--host", "127.0.0.1", "--port", LLM_PORT]


def leash():
    """Ties programs to this one: whatever way ours ends, Windows ends them too. Otherwise they would stay on the graphics card."""
    k = ctypes.WinDLL("kernel32")
    k.CreateJobObjectW.restype = ctypes.c_void_p
    k.SetInformationJobObject.argtypes = ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32
    k.AssignProcessToJobObject.argtypes = ctypes.c_void_p, ctypes.c_void_p
    job, limits = k.CreateJobObjectW(None, None), ctypes.create_string_buffer(144)       # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    struct.pack_into("<I", limits, 16, 0x2000)                                          # kill them when the job's last handle closes: ours
    k.SetInformationJobObject(job, 9, limits, len(limits))
    return lambda proc: k.AssignProcessToJobObject(job, int(proc._handle))


tie = leash() if os.name == "nt" else lambda proc: None


class Service:
    def __init__(self, name, label, command, check, patience):
        self.name, self.label, self.command, self.check, self.patience = name, label, command, check, patience
        self.proc = None
        self.up = False
        self.since = 0.0               # when it was started
        self.restarts = 0
        self.log = config.LOG_DIR / f"{name}.log"

    def start(self):
        self.log.parent.mkdir(parents=True, exist_ok=True)
        if self.log.exists() and self.log.stat().st_size > 20_000_000:
            self.log.replace(self.log.with_suffix(".old.log"))
        out = open(self.log, "ab")
        out.write(f"\n--- started {time.strftime('%Y-%m-%d %H:%M:%S')}\n".encode())
        out.flush()
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self.proc = subprocess.Popen(self.command, stdout=out, stderr=subprocess.STDOUT, cwd=config.ROOT, creationflags=flags)
        tie(self.proc)
        out.close()
        self.up, self.since = False, time.time()

    def kill(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(10)

    def status(self):
        return {"name": self.name, "label": self.label, "up": self.up, "restarts": self.restarts}


class Services:
    """Starts them, watches them, restarts them."""

    def __init__(self, on_change=None):
        self.on_change = on_change or (lambda: None)
        brain = config.LLM_LABELS.get(config.LLM_MODEL.name, config.LLM_MODEL.stem)
        self.llm = Service("brain", brain, llm_command(), self._llm_ok, 90)
        label = config.VOICE_LABELS[config.VOICE_ENGINE]
        self.voice = Service("voice", label, [sys.executable, "-m", "app.voice.server"], self._voice_ok,
                             180 if config.VOICE_ENGINE == "drama3" else 90)
        self.all = [self.llm, self.voice]
        self.http = httpx.AsyncClient(timeout=3)
        self.tasks = []

    async def _llm_ok(self):
        try:
            return (await self.http.get(LLM_BASE + "/health")).status_code == 200
        except httpx.HTTPError:
            return False

    async def _check_existing_brain(self):
        """Don't label an older, separately started llama-server as the selected local model."""
        if config.LLM_MODEL.name not in (config.HUIHUI_2B, config.HUIHUI_4B):
            return
        response = await self.http.get(LLM_BASE + "/v1/models")
        response.raise_for_status()
        models = response.json().get("data", [])
        if not any(Path(m.get("id", "")).name == config.LLM_MODEL.name for m in models):
            raise RuntimeError(f"Another brain is running on port {LLM_PORT}. Close it before starting {self.llm.label}.")

    async def _voice_ok(self):
        try:
            _, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", config.VOICE_PORT), 2)
            w.close()
            return True
        except (OSError, asyncio.TimeoutError):
            return False

    async def start(self):
        existing = await self.llm.check()
        if existing:
            await self._check_existing_brain()
        elif config.LLM_MODEL.name in (config.HUIHUI_2B, config.HUIHUI_4B) and not config.LLM_MODEL.is_file():
            raise RuntimeError(f"Missing brain model at {config.LLM_MODEL}. Check LLM_MODEL or switch back to Gemma.")
        shutil.rmtree(PROMPTS, ignore_errors=True)         # left from the last time
        PROMPTS.mkdir(parents=True, exist_ok=True)
        for s in self.all:
            running = existing if s is self.llm else await s.check()
            if running:                                # use an existing helper without owning it
                s.up = True
                print(f"[services] {s.label.lower()} was already running", flush=True)
            else:
                s.start()
            self.tasks.append(asyncio.create_task(self._watch(s)))

    async def _watch(self, s):
        misses, quick = 0, 0
        while True:
            await asyncio.sleep(0.5 if not s.up else 2)
            ok = await s.check()
            if ok:
                misses = 0
                if not s.up:
                    s.up = True
                    if s is self.llm:                  # not earlier: Windows forgets it when a program starts using the card
                        gpu.goes_first(s.proc)
                    print(f"[services] {s.label.lower()} ready after {time.time() - s.since:.0f} s", flush=True)
                    self.on_change()
                if time.time() - s.since > 120:
                    quick = 0
                continue
            dead = s.proc and s.proc.poll() is not None
            misses += 1
            if dead or (s.up and misses >= 3) or (not s.up and s.proc and time.time() - s.since > s.patience):
                if s.up or dead:
                    s.up = False
                    self.on_change()
                quick += 1
                wait = min(2 ** (quick - 1), 30) if quick > 1 else 0    # keeps failing: give it more and more room
                print(f"[services] {s.label.lower()} stopped working; starting it again" + (f" in {wait} s" if wait else ""), flush=True)
                s.kill()
                await asyncio.sleep(wait)
                s.restarts += 1
                misses = 0
                s.start()

    def llm_is_broken(self):
        """It looks alive, but it answers nonsense or not at all."""
        if self.llm.proc and self.llm.up:
            print("[services] the language model doesn't answer properly; restarting it", flush=True)
            self.llm.kill()

    async def stop(self):
        for t in self.tasks:
            t.cancel()
        for s in self.all:
            s.kill()
        await self.http.aclose()

    def status(self):
        return [s.status() for s in self.all]
