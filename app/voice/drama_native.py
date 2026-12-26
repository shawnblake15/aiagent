"""Small binding to audio.cpp v0.9.9's streaming C API, used only in the voice process.

See https://github.com/0xShug0/audio.cpp/blob/v0.9.9/include/audiocpp.h
One session owns one copy of Drama 3. All session calls run on one worker.
"""
import ctypes as c
from contextlib import ExitStack
import os

import numpy as np

from tools.drama_runtime import GGUF, LIB_DIR, MODEL_DIR


class ModelConfig(c.Structure):
    _fields_ = [(name, c.c_char_p) for name in ("family_hint", "config_id", "weight_id", "model_spec_override")]


class Backend(c.Structure):
    _fields_ = [("backend", c.c_char_p), ("device", c.c_int), ("threads", c.c_int)]


HANDLE = c.c_void_p
STRING = c.c_char_p
FLOATS = c.POINTER(c.c_float)
EVENT = c.CFUNCTYPE(None, HANDLE, HANDLE)
NOT_AVAILABLE = 7


def _bind(lib):
    """Declare pointers explicitly so Windows never truncates a 64-bit handle."""
    def bind(name, result, *args):
        f = getattr(lib, "audiocpp_" + name)
        f.argtypes, f.restype = args, result
        setattr(lib, name, f)

    bind("abi_version", c.c_uint32)
    if lib.abi_version() >> 8 != 7:
        raise RuntimeError("Drama 3 requires the bundled audio.cpp 0.7 ABI")
    bind("last_error", STRING)
    out = c.POINTER(HANDLE)
    bind("registry_create", c.c_int, STRING, out)
    bind("model_load", c.c_int, HANDLE, STRING, c.POINTER(ModelConfig), HANDLE, out)
    bind("options_create", HANDLE)
    bind("options_set", c.c_int, HANDLE, STRING, STRING)
    bind("session_create", c.c_int, HANDLE, STRING, STRING, c.POINTER(Backend), HANDLE, out)
    bind("request_create", HANDLE)
    bind("request_set_text", c.c_int, HANDLE, STRING, STRING)
    bind("request_set_option", c.c_int, HANDLE, STRING, STRING)
    bind("request_set_voice_audio", c.c_int, HANDLE, FLOATS, c.c_size_t, c.c_int, c.c_int)
    bind("stream_set_event_callback", c.c_int, HANDLE, EVENT, HANDLE)
    bind("stream_start", c.c_int, HANDLE, HANDLE)
    bind("stream_finish", c.c_int, HANDLE, out)
    bind("event_as_result", HANDLE, HANDLE)
    bind("result_audio", c.c_int, HANDLE, c.POINTER(FLOATS), c.POINTER(c.c_size_t),
         c.POINTER(c.c_int), c.POINTER(c.c_int))
    for name in ("registry", "model", "options", "session", "request", "result"):
        bind(name + "_free", None, HANDLE)


class DramaSession:
    def __init__(self, runtime):
        libs = (runtime / LIB_DIR).resolve()
        with ExitStack() as temporary:
            # Keep this search directory open while dynamically loading the GGML backends.
            temporary.enter_context(os.add_dll_directory(libs))
            self.lib = lib = c.CDLL(str(libs / "audiocpp.dll"))
            _bind(lib)
            registry, model, self.session = HANDLE(), HANDLE(), HANDLE()
            self._check(lib.registry_create(None, c.byref(registry)))
            temporary.callback(lib.registry_free, registry)
            cfg = ModelConfig(b"fish_drama3")
            path = (runtime / MODEL_DIR / GGUF).resolve()
            # audio.cpp builds a Windows std::filesystem::path from this narrow string.
            self._check(lib.model_load(registry, str(path).encode("mbcs"), c.byref(cfg), None, c.byref(model)))
            temporary.callback(lib.model_free, model)
            opts = lib.options_create()
            if not opts:
                raise MemoryError("audio.cpp could not allocate session options")
            temporary.callback(lib.options_free, opts)
            for key, value in ((b"moe_cpu_expert_layers", b"0"), (b"fish_drama3.perf_mode", b"cuda_perf"),
                               (b"fish_drama3.context_length", b"2048")):
                self._check(lib.options_set(opts, key, value))
            backend = Backend(b"cuda", 0, 8)
            self._check(lib.session_create(model, b"tts", b"streaming", c.byref(backend), opts, c.byref(self.session)))
            # Per the C ABI the session keeps its model and registry alive.

    def close(self):
        if self.session:
            self.lib.session_free(self.session)
            self.session = None

    def _check(self, status):
        if status:
            raise RuntimeError(self.lib.last_error().decode("utf-8", "replace"))

    def _audio(self, event):
        samples, frames, rate, channels = FLOATS(), c.c_size_t(), c.c_int(), c.c_int()
        status = self.lib.result_audio(self.lib.event_as_result(event), c.byref(samples), c.byref(frames),
                                       c.byref(rate), c.byref(channels))
        if status == NOT_AVAILABLE:
            return None  # Metadata-only events are allowed.
        self._check(status)
        if rate.value != 44100 or channels.value != 1:
            raise ValueError("Drama 3 must emit mono 44.1 kHz audio")
        if frames.value:
            # The event's audio is borrowed only for the duration of this callback.
            return np.ctypeslib.as_array(samples, shape=(frames.value,)).copy()

    def speak(self, text, reference, emit):
        """Push 44.1 kHz chunks synchronously, including the last partial codec batch."""
        lib = self.lib
        audio, transcript = reference
        failure = []

        @EVENT
        def receive(event, _):
            if failure:
                return
            try:
                chunk = self._audio(event)
                if chunk is not None:
                    emit(chunk)
            except BaseException as exc:
                # ctypes callbacks cannot propagate exceptions through C.
                failure.append(exc)

        with ExitStack() as cleanup:
            req = lib.request_create()
            if not req:
                raise MemoryError("audio.cpp could not allocate a speech request")
            cleanup.callback(lib.request_free, req)
            self._check(lib.request_set_text(req, text.encode(), None))
            self._check(lib.request_set_voice_audio(req, audio.ctypes.data_as(FLOATS), len(audio), 24000, 1))
            self._check(lib.request_set_option(req, b"reference_text", transcript.encode()))
            # Bound runaway generations on short phrases. Long lines are chunked by audio.cpp.
            limit = min(1024, 64 + 18 * len(text.split()))
            self._check(lib.request_set_option(req, b"max_tokens", str(limit).encode()))
            self._check(lib.stream_set_event_callback(self.session, receive, None))
            cleanup.callback(lib.stream_set_event_callback, self.session, EVENT(), None)
            self._check(lib.stream_start(self.session, req))
            result = HANDLE()
            self._check(lib.stream_finish(self.session, c.byref(result)))
            lib.result_free(result)
        if failure:
            raise failure[0]
