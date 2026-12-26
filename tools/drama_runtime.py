"""Pinned Windows x64 audio.cpp and Fish Audio Drama 3 P95 for the 3090."""
import hashlib
from pathlib import Path
from zipfile import ZipFile


MODEL_DIR = Path("models", "Drama3-P95")
GGUF = "drama3-zhen-p95-Q4_K_S.gguf"
LIB_DIR = Path("audio.cpp", "libs")
WEIGHTS_URL = ("https://huggingface.co/CWTchen/drama-3-zhen-p95-GGUF/resolve/"
               "84d9f6d5a53dc3f3fe61b675b0d2f25c5dc97fcd/")
FILES = {
    "LICENSE": (19685, "733a32442087acbda12ecafe8e71eb8ee5890c89b50ce7ac4ea3777faa3c823e"),
    "NOTICE": (2000, "3a936c744bd734e55f122c87822c6ce98370d412c17a0155f2c72b139cf096e0"),
    GGUF: (18278612160, "283442cdbe0e2c332aa2e0ec0b6808b9e5b6c569b02d52204eed9a85501e3b6d"),
}
RELEASE_URL = "https://github.com/0xShug0/audio.cpp/releases/download/v0.9.9/"
ARCHIVES = {
    "audio-v0.9.9-lib-windows-x64-cuda12.4.zip":
        (463685044, "0b2d286f1aecbfa199de530c14dffe85aeab213351de405a2ca65f3923df2de0"),
    "audio-v0.9.9-cudart-windows-x64-cuda12.4.zip":
        (607273675, "e395a4bbbb25222abc8af420d5cc29f8dedd0795a23ee3bd675c737572338dc4"),
}
DLLS = ("audiocpp.dll", "ggml.dll", "ggml-base.dll", "ggml-cpu-alderlake.dll", "ggml-cuda.dll",
        "cudart64_12.dll", "cufft64_11.dll", "cublas64_12.dll", "cublasLt64_12.dll")


def required_files(runtime: Path) -> list[Path]:
    return ([runtime / MODEL_DIR / name for name in FILES]
            + [runtime / LIB_DIR / name for name in DLLS])


def check(runtime: Path) -> list[str]:
    errors = []
    for path in required_files(runtime):
        if not path.is_file() or not path.stat().st_size:
            errors.append(f"Missing Drama 3 file: {path}")
        elif path.name in FILES:
            size, digest = FILES[path.name]
            with path.open("rb") as source:
                if path.stat().st_size != size or hashlib.file_digest(source, "sha256").hexdigest() != digest:
                    errors.append(f"Invalid Drama 3 file: {path}")
    return errors


def install(runtime: Path):
    from tools.base_runtime import fetch

    for name, (size, digest) in FILES.items():
        fetch(WEIGHTS_URL + name, runtime / MODEL_DIR / name, size, digest)
    for name, (size, digest) in ARCHIVES.items():
        archive = runtime / "downloads" / name
        fetch(RELEASE_URL + name, archive, size, digest)
        # The library archive contains libs/ plus the header and license. NVIDIA's
        # companion archive contains bare DLLs, which must sit beside audiocpp.dll.
        destination = runtime / (LIB_DIR if "-cudart-" in name else "audio.cpp")
        with ZipFile(archive) as zipfile:
            zipfile.extractall(destination)
    missing = [str(path) for path in required_files(runtime) if not path.is_file()]
    if missing:
        raise RuntimeError(f"Drama 3 installation is incomplete. Missing {', '.join(missing)}")
