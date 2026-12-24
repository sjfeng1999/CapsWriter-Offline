"""Reproduce the model release from pinned public assets or verified local weights."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core" / "tools"))
from model_store import MANIFEST, digest, install, parts

ENCODERS = "https://github.com/HaujetZhao/CapsWriter-Offline/releases/download/models/Qwen3-ASR-1.7B-q5_k.zip"
ENCODER_SHA = "f40040fe62a5ef0c09f8699fdbcb30f18bb8ae2bcd515ed4954e1f62b8b0e88f"


def extract_encoders(models, directory):
    archive = directory / "encoders.zip"
    subprocess.run(["curl", "-fLsS", "--retry", "3", "-o", archive, ENCODERS], check=True)
    if digest(archive) != ENCODER_SHA:
        raise ValueError("Encoder archive checksum mismatch")
    with zipfile.ZipFile(archive) as z:
        for model in models:
            dest = ROOT / model["path"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(f"{dest.parent.name}/{dest.name}") as inp, dest.open("xb") as out:
                shutil.copyfileobj(inp, out, 1024 * 1024)


def prepare(output):
    output.mkdir(parents=True, exist_ok=True)
    pending = [m for m in MANIFEST["files"] if not m["urls"] and not (ROOT / m["path"]).exists()]
    if pending:
        with tempfile.TemporaryDirectory() as temp:
            extract_encoders(pending, Path(temp))
    for model in MANIFEST["files"]:
        path = ROOT / model["path"]
        if not path.exists():
            install(model, ROOT, "huggingface")
        if digest(path) != model["sha256"]:
            raise ValueError(f"Unexpected model contents in {path}")
        with path.open("rb") as src:
            for name, _, size, checksum in parts(model):
                dest = output / name
                with dest.open("wb") as out:
                    remaining = size
                    while remaining:
                        data = src.read(min(remaining, 4 * 1024 * 1024))
                        if not data:
                            raise EOFError(name)
                        out.write(data)
                        remaining -= len(data)
                if digest(dest) != checksum:
                    raise ValueError(f"Bad part {name}")
    shutil.copy(ROOT / "core/tools/weights.json", output)
    shutil.copy(ROOT / "models/LICENSE-Qwen.txt", output)
    shutil.copy(ROOT / "models/README.md", output / "Model-Sources.md")
    listing = [f"{digest(p)}  {p.name}\n" for p in sorted(output.iterdir()) if p.name != 'SHA256SUMS']
    (output / "SHA256SUMS").write_text("".join(listing), encoding="utf-8")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
