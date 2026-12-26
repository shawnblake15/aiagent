"""Install the new PC's local models. This never starts the app or reads provider settings."""
from pathlib import Path

from . import base_runtime, drama_runtime, nano_runtime


def main():
    runtime = Path(__file__).resolve().parents[1] / ".runtime"
    runtime.mkdir(exist_ok=True)
    print("Installing Qwen3.5 2B Abliterated, llama.cpp and supporting speech models")
    base_runtime.install_base(runtime)
    print("Installing Cohere Transcribe 2 Nano for the CPU")
    nano_runtime.install(runtime)
    print("Installing Drama 3 P95 and audio.cpp for the RTX 3090")
    drama_runtime.install(runtime)


if __name__ == "__main__":
    main()
