"""English Cohere Transcribe 2 Nano ONNX export for offline CPU recognition."""
from pathlib import Path

SOURCE = ("https://huggingface.co/no1s-aip-hf/cohere-transcribe-2.0-nano-onnx/resolve/"
          "fe9309cc406c3b1ad7647bba2d562d2503d155f3/")
DIRECTORY = Path("models", "cohere-transcribe-2-nano")
FILES = {
    # Full precision encoder preserves recognition accuracy. Only the decoder uses INT8.
    "encoder.onnx": (1469924837, "8478bea8d3a7a1e913c136bfb2c7ce72a56af9a35be2add10a73460a0f836311"),
    "decoder.int8.onnx": (142851956, "b09a5e69f785156e3e6ab4283b05c1ea5ac2f8b4e286419ee9562c67b56ea9d2"),
    "prompts.json": (1607, "ad172b76586980eb0f691686eafba4d7c39686a2b95623d6f9a94703efd6f7ed"),
    "vocab.json": (169399, "a2aee187518d09407f2ee09c01adbda6d0318226a6dd369894dac6c4bc5ce64d"),
    "LICENSE": (11358, "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"),
}


def install(runtime: Path):
    from .base_runtime import fetch

    for name, (size, digest) in FILES.items():
        fetch(SOURCE + name, runtime / DIRECTORY / name, size, digest)


def check(runtime: Path) -> list[str]:
    from .base_runtime import verified

    return [f"Missing or invalid Cohere file: {name}" for name, (size, digest) in FILES.items()
            if not verified(runtime / DIRECTORY / name, size, digest)]
