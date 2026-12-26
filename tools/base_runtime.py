"""Pinned Windows x64 files for Switchboard. Installation never imports app.config or reads .env."""
import hashlib
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from zipfile import ZipFile


QWEN = "Huihui-Qwen3.5-2B-abliterated.Q4_K_M.gguf"
HF = "https://huggingface.co/"
PHONON = HF + "gradium/phonon-31m-en/resolve/a924866d9e6e2ad91fc3c797d3ef28587f021026/"
VOICES = HF + "gradium/phonon-voices/resolve/6eb682034a8b7ddf8b0cc14664975b93f1bcb403/voices/"
MODELS = {
    QWEN: (HF + "mradermacher/Huihui-Qwen3.5-2B-abliterated-GGUF/resolve/"
           "7f5aee7d2dc4df18bd67eab85ea81e0bc2e98a2c/" + QWEN,
           1270809024, "aa25eea787afe56a097268f7ed3460cb623e1901d2e89cd2b654cabb42f80636"),
    "silero_vad.onnx": ("https://raw.githubusercontent.com/snakers4/silero-vad/"
                        "63d4a2a7bfce8cd9bb39ed8fa0afcb5236d73e01/src/silero_vad/data/silero_vad.onnx",
                        2204103, "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31"),
    "smart-turn-v3.2-cpu.onnx": (HF + "pipecat-ai/smart-turn-v3/resolve/"
                                 "f766f81d3cfdf7737ac64aad813d91bbfd56bf93/smart-turn-v3.2-cpu.onnx",
                                 8679182, "2bb026316b14a660486a75b1733cd3fbab8c2fd0314dc9af7be49f8cca967e4f"),
    "phonon/config.json": (PHONON + "config.json", 4634, "b5d0f88353638370d94035b7d73d7d6577c0554d78f8d7ecfd40490aae39ae85"),
    "phonon/tokenizer.json": (PHONON + "tokenizer.json", 277967, "691a00068fa7b989f2f3e5ae5daa2d1a5bb319f2d5360deafcfb19a8bb6e7936"),
    "phonon/default-voice.safetensors": (PHONON + "default-voice.safetensors", 256136, "dc537478eaadc1a5257fcda2e3501ab81e14c111a5d95a5838f350db2afd0f1a"),
    "phonon/model.q8.gguf": (PHONON + "model.q8.gguf", 64512352, "a7d9aad2cd6dc66473f24a08bc6d2939030ef4d751ef82349361fbef3272dbae"),
    "phonon/LICENSE": (PHONON + "LICENSE", 11357, "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4"),
}

# The existing clear-voice fallback uses these display names, not the catalogue IDs.
CLEAR_VOICES = {
    "Alfie": ("X6NceqF285Gr04gb", "4de75497fff3030168e8aa6dca23ffeb332b1bc8c25d0bf3507ceadac953ae9c"),
    "Delia": ("nGzMHMPAWGaJFHOo", "a0c3dcb91b2247eca56536be9ae8e8becc1c807b1136c5fe101552d6a155b24a"),
    "Easton": ("LMDIYE0Oa377Qh6Z", "45c582673cb20edb04ddcca2b5a8865ddfb0a82599efadb269021e87d20fbdd4"),
    "Everly": ("vjFyp2BcCyTlUmYb", "958ea94da14f46dd48c7f64adac11ed2ad2aa45f7ccd165dfebab5272664402e"),
    "Freya": ("GgfEkEJtxZR7gnpy", "eb3cd47418349e618408c16bea7153988b3ad04b41a6033039dd474a9a4dcd23"),
    "Hadley": ("bXwrkHhURL1VFJdG", "a879938aa9a2df0a8220bdadef88137929f71e887bd91e7db205bd5fa11661d2"),
    "Juniper": ("NIWIOv5vTi5eRMj8", "444378eb06b7c492b86e8fc7d13e4db1a3c0cf3e68891a960bf6f0a41a13ef35"),
    "Maeve": ("6PWnV0Nq4wu7RVBT", "56494ee67d533ad227ff0dfd0b1c13ff5aa91f1ad6e596e66c2986ba3005e844"),
    "Miles": ("d9XCyhjo4JhkHF1d", "eab20e4f159b48cfbc01b1885804e24f681f80e7a64f909182763a4e3361bee8"),
    "Spencer": ("JOW0vchyswkQUMDS", "cc9ac1107b0ffce282374a19beb7bfa95847724e6b7afbac991b4ae4277d5e6d"),
    "Teddy": ("Zn7g6NxLqXlJb7Qi", "baea0ea9506f3237a5ebfc61afb7c72dbd189c5603b199ef42fbb00dbda379e0"),
    "Trevor": ("0zLApsZfVLLNaEGl", "dc1341c8937af5534e6bbcc5c0fc5e7c10312229b59061228074f93683fe2261"),
    "Zoey": ("NbpkqMVS3CJeq2j8", "97c7f8c253413574406ab80dd23f49c3ebb2517163b00a9bf86b9c4cf43e7e23"),
}
for _name, (_id, _sha) in CLEAR_VOICES.items():
    MODELS[f"phonon/voices/{_name}.safetensors"] = (VOICES + _id + ".safetensors", 256136, _sha)

# Match the Windows CUDA release used by app.services.llm_command.
RELEASE = "https://github.com/ggml-org/llama.cpp/releases/download/b13171/"
ARCHIVES = {
    "llama-b13171-bin-win-cuda-12.4-x64.zip": (377856069, "eeb76673d161f9711eccc069628d922ed2e21447f9204908a8b51c48bf07207b"),
    "cudart-llama-bin-win-cuda-12.4-x64.zip": (391443627, "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6"),
}
# Keep only the server and its dependencies, including the 14900K and generic CPU backends.
SERVER = {
    "cublas64_12.dll": (100033536, "e40202fe4223c1cd2d2dce7beec59e1ed61c7801bd827309183be9b50e358f4c"),
    "cublasLt64_12.dll": (473551360, "2a896460bef60ed57ef32b0875812f355a6984e671d638bb632f5e8c1d7a831f"),
    "cudart64_12.dll": (553984, "d28e42265da7462162a54da6b7a99ea4fa2caf8139d862bb500db875d0b32dfc"),
    "ggml-base.dll": (857600, "98b61e5f1fa447c1805d7599ab1ddcccd70251c82079d5c3f27f7fbef0a7cac9"),
    "ggml-cpu-alderlake.dll": (1521664, "a549250affa980778027b7111c26324e6e68e53caf3c57ca28e32f6b97c07686"),
    "ggml-cpu-x64.dll": (979968, "fd4957f8306ae6fbf67282a1cad9ba0cd9a74630e7763f1296a85d8931e7bfa8"),
    "ggml-cuda.dll": (815746560, "7004162334c173f78375801ef0ad1bc2ab1d9abdc143bef66d7c01cd1464a8df"),
    "ggml.dll": (78848, "5287c4d70ff6b95af6fa4404657f4ecd703090b22d37edf84c3cb03860239a55"),
    "libomp.dll": (856064, "1e4222f195d84e7355109d778e751dfe3c085e42c947f7fe3d7853181329dd40"),
    "LICENSE-LLVM-OpenMP": (19741, "fdad1758a9e1f9d5a81e18879b3406772115edc92c24bfa36b70c654f325e8e4"),
    "llama-common.dll": (8863744, "464eabe4fb2f37e2c517e7e4b670238bd43bc7916283c2f6d32e96eedc6402de"),
    "llama-server-impl.dll": (10194432, "a8ab4e81483359fd9a684af64518026caf326c4ed0afbf67f36d6753b15b2a33"),
    "llama-server.exe": (10240, "8f3d4c007ce18d85ceb1258030510c4270a4a6d4cc6273a29ac348d4a580f9a9"),
    "llama.dll": (4367872, "487bdf111f932819f892907f4b66c0dac21a4bb8380374ed1f42b931cecd10c2"),
    "mtmd.dll": (3096064, "6567296e0f8560075027600ba4c76231148f07d2bcc4d29941b0c12c099bde88"),
}


def verified(path: Path, size: int, digest: str) -> bool:
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest.lower()


def fetch(url: str, path: Path, size: int, digest: str):
    """Resume a partial transfer and publish only after size and SHA-256 checks."""
    if verified(path, size, digest):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    offset = part.stat().st_size if part.is_file() else 0
    if offset >= size and not verified(part, size, digest):
        offset = 0
    if offset < size:
        print(f"Downloading {path.name} ({size:,} bytes, starting at {offset:,})", flush=True)
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        with urlopen(Request(url, headers=headers), timeout=120) as response:
            if response.status == 200:
                offset = 0  # The server ignored our range, so restart the transfer.
            elif response.status != 206 or not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                raise OSError(f"Invalid download range for {path.name}")
            with part.open("ab" if offset else "wb") as output:
                while block := response.read(1024 * 1024):
                    offset += len(block)
                    if offset > size:
                        raise OSError(f"Unexpected download size for {path.name}")
                    output.write(block)
                    if offset % 100_000_000 < len(block):
                        print(f"  {offset / size:.0%}", flush=True)
    if offset < size:
        raise OSError(f"Incomplete download of {path.name}. Rerun setup to resume.")
    if not verified(part, size, digest):
        part.unlink()
        raise OSError(f"SHA-256 mismatch for {path.name}. Rerun setup.")
    part.replace(path)


def _missing_server(folder):
    return [name for name, spec in SERVER.items() if not verified(folder / name, *spec)]


def _install_server(runtime):
    target = runtime / "llama124"
    missing = _missing_server(target)
    if not missing:
        return
    target.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=runtime) as temp:
        stage = Path(temp)
        for name, spec in ARCHIVES.items():
            archive = runtime / "cache" / "packages" / name
            fetch(RELEASE + name, archive, *spec)
            with ZipFile(archive) as z:
                for entry in z.infolist():
                    filename = Path(entry.filename).name
                    if filename in missing and not entry.is_dir():
                        with z.open(entry) as src, (stage / filename).open("wb") as dest:
                            copyfileobj(src, dest, 1024 * 1024)
        for name in missing:
            if not verified(stage / name, *SERVER[name]):
                raise OSError(f"Missing or damaged file in llama.cpp release: {name}")
        for name in missing:
            (stage / name).replace(target / name)


def check_base(runtime: Path) -> list[str]:
    """Offline integrity check for the models and the installed native server."""
    failures = [str(runtime / "llama124" / name) for name in _missing_server(runtime / "llama124")]
    for name, (_, size, digest) in MODELS.items():
        path = runtime / "models" / name
        if not verified(path, size, digest):
            failures.append(str(path))
    return failures


def install_base(runtime: Path):
    """Use the launcher's runtime root, independent of the original PC's drive layout."""
    _install_server(runtime)
    for name, (url, size, digest) in MODELS.items():
        fetch(url, runtime / "models" / name, size, digest)
