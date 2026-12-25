"""Overlay the tracked Python fork on the verified Windows x64 runtime."""
from pathlib import Path
import hashlib
import subprocess
import sys
import tempfile
import zipfile

BASE = "https://github.com/HaujetZhao/CapsWriter-Offline/releases/download/v2.6/CapsWriter-Offline-20260914.zip"
SHA = "40a46100e2b221ed487d85aa923a38f8f722090bf1fa86975b701baceafbb6f4"
ROOT = Path(__file__).resolve().parents[1]
PREFIX = "CapsWriter-Offline/"
RUNTIME = ("internal/", "core/server/engines/llama/bin/")
ENTRY = {"start_client.exe", "start_server.exe"}
FILES = {"LICENSE", "readme.md", "config_client.py", "config_server.py", "download-models.cmd",
         "setup-windows.cmd", "start-windows.ps1", "hot.txt", "hot-rule.txt", "hot-server.txt"}


def add(output, name, data):
    info = zipfile.ZipInfo(PREFIX + name)
    output.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=3)


def prepare(base, output):
    with base.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != SHA:
            raise ValueError("Upstream package checksum mismatch")
    files = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    with zipfile.ZipFile(base) as upstream, zipfile.ZipFile(output, "w") as out:
        for item in upstream.infolist():
            name = item.filename.removeprefix(PREFIX)
            if not item.is_dir() and (name in ENTRY or name.startswith(RUNTIME)):
                add(out, name, upstream.read(item))
        for name in files:
            if name in FILES or (name.startswith(("core/", "assets/", "LLM/", "docs/", "models/"))
                                 and not name.endswith((".ipynb", ".bak")) and not name.startswith(RUNTIME)):
                data = (ROOT / name).read_bytes()
                if name.endswith((".cmd", ".ps1")):
                    data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
                add(out, name, data)
    with zipfile.ZipFile(output) as z:
        if z.testzip() or len(z.namelist()) != len(set(z.namelist())):
            raise ValueError("Invalid program archive")
        for name in FILES | ENTRY | {"core/tools/weights.json", "core/server/worker/disfluency.py",
                                     "core/server/engines/llama/bin/ggml-vulkan.dll"}:
            z.getinfo(PREFIX + name)
    with output.open("rb") as f:
        checksum = hashlib.file_digest(f, "sha256").hexdigest()
    output.with_suffix(".sha256").write_text(f"{checksum}  {output.name}\n", encoding="ascii")


if __name__ == "__main__":
    output = Path(sys.argv[1])
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp) / "official.zip"
        if len(sys.argv) > 2:
            base = Path(sys.argv[2])
        else:
            subprocess.run(["curl", "-fLsS", "--retry", "3", "-o", base, BASE], check=True)
        prepare(base, output)
