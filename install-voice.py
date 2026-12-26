"""Install VoxCPM2 once, using Switchboard's existing Windows x64 Python 3.12 runtime."""
import hashlib
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from zipfile import ZipFile

from app import config


MODEL = "https://huggingface.co/openbmb/VoxCPM2/resolve/7936080b41163874f38610f46f438e2c0757f9fd/"
FILES = {
    "config.json": (4336, "405f0dcd92f7feba6011ed4eac5c8d4f74cba9712f07fd5cfa3063bbdd95402c"),
    "special_tokens_map.json": (1632, "068594063e37662c02b21acf42ebb334ef6a74fb810e68a2368f88f08351de76"),
    "tokenizer_config.json": (5059, "e78a3ebb48a0b9437efd1823b6b726c823da89e49dd8bcc90c02419d9baa772b"),
    "tokenizer.json": (3676772, "f8984687e4a92a3503d521396d454b7d68e9fdaab2a0288eb3536c7c1aa4bc20"),
    "audiovae.pth": (376951122, "94b5d51e107e0507d4acc976cfdadb64edd6fd06d1f751dadbf2fd1594274bf1"),
    "model.safetensors": (4580080592, "f7f964cfa9da23653baec6e6f7750719977ad944ed9f95fe52fe3a620506891d"),
}

# These four wheels contain only package directories and metadata. Keep their licenses
# and leave the main environment, its CUDA build of torch, and the other voices alone.
PYPI = "https://files.pythonhosted.org/packages/"
WHEELS = (
    (PYPI + "f5/50/76e912427684f7e71d443d9542802ad33df8764ef3bba954b96feeab41ba/voxcpm-2.0.3-py3-none-any.whl",
     88270, "24da58a30d094a9e9a7ead450ae9cffda0d31eaeba620b61ad99179dd87e486b"),
    (PYPI + "b5/ba/c63c5786dfee4c3417094c4b00966e61e4a63efecee22cb7b4c0387dda83/librosa-0.11.0-py3-none-any.whl",
     260749, "0b6415c4fd68bff4c29288abe67c6d80b587e0e1e2cfb0aad23e4559504a7fa1"),
    (PYPI + "83/60/d497a310bde3f01cb805196ac61b7ad6dc5dcf8dce66634dc34364b20b4f/lazy_loader-0.4-py3-none-any.whl",
     12097, "342aa8e14d543a154047afb4ba8ef17f5563baad3fc610d7b15b213b0f119efc"),
    ("https://download-r2.pytorch.org/whl/cu130/torchaudio-2.11.0%2Bcu130-cp312-cp312-win_amd64.whl",
     1722734, "f74949f9ace1e4a6cf9468bdb3211b9cfa0af6ea348125471ac71c8621d6c77d"),
)


def verified(path, size, digest):
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def fetch(url, path, size, digest):
    """Resume interrupted transfers on rerun. Publish only a complete, verified file."""
    if verified(path, size, digest):
        print(f"Verified {path.name}")
        return
    part = path.with_name(path.name + ".part")
    offset = part.stat().st_size if part.exists() else 0
    if offset < size:
        print(f"Downloading {path.name} ({size:,} bytes)", flush=True)
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        with urlopen(Request(url, headers=headers), timeout=90) as response:
            if response.status == 200:  # The server may ignore a Range header.
                offset = 0
            elif response.status != 206 or not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                raise OSError(f"Unexpected download range for {path.name}")
            with part.open("ab" if offset else "wb") as output:
                while block := response.read(1024 * 1024):
                    output.write(block)
                    offset += len(block)
                    if offset % 100_000_000 < len(block):
                        print(f"  {offset / size:.0%}", flush=True)
    if offset < size:
        raise OSError(f"Incomplete download of {path.name}. Run this installer again to resume.")
    if not verified(part, size, digest):
        part.unlink()
        raise OSError(f"SHA-256 verification failed for {path.name}. Run this installer again.")
    part.replace(path)


def install_libraries():
    target = config.RUNTIME / "vox-libs"
    with TemporaryDirectory(dir=config.RUNTIME) as temp:
        stage = Path(temp) / "vox-libs"
        for url, size, digest in WHEELS:
            wheel = Path(temp) / url.rsplit("/", 1)[1].replace("%2B", "+")
            package, version, _ = wheel.name.split("-", 2)
            if target.exists():
                if not ((target / package / "__init__.py").is_file()
                        and (target / f"{package}-{version}.dist-info" / "METADATA").is_file()):
                    raise OSError(f"{target} already exists and lacks {package} {version}. "
                                  "Move that folder aside and rerun the installer.")
                continue
            fetch(url, wheel, size, digest)
            with ZipFile(wheel) as archive:
                archive.extractall(stage)
        if stage.exists():
            stage.rename(target)


def main():
    python = config.RUNTIME / "venv" / "Scripts" / "python.exe"
    if (sys.implementation.cache_tag != "cpython-312" or sys.platform != "win32"
            or sys.maxsize < 2**32 or not python.is_file()):
        raise SystemExit(f"Use Switchboard's Windows x64 Python 3.12 runtime at {python}.")
    install_libraries()
    folder = config.MODELS_DIR / "VoxCPM2"
    folder.mkdir(parents=True, exist_ok=True)
    for name, (size, digest) in FILES.items():
        fetch(MODEL + name, folder / name, size, digest)
    print(f"VoxCPM2 is ready for offline use in {folder}.")


if __name__ == "__main__":
    try:
        main()
    except OSError as error:
        raise SystemExit(f"Voice installation failed. {error}") from error
