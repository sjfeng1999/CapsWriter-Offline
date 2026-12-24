"""带分卷校验的模型下载工具，仅需 Python 标准库。"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
from http.client import HTTPException
import json
from pathlib import Path
import shutil
import time
import zlib
from urllib.request import Request, urlopen

MANIFEST = json.loads(Path(__file__).with_name("weights.json").read_text(encoding="utf-8"))
ROOT = Path(__file__).resolve().parents[2]
PART_SIZE = MANIFEST["part_size"]
# 上游 20260914 运行包对应的模型 ZIP 内，两个 ONNX 条目均使用原始 DEFLATE。
_ARCHIVE = "https://github.com/HaujetZhao/CapsWriter-Offline/releases/download/models/Qwen3-ASR-1.7B-q5_k.zip"
_PACKED = {
    "qwen3_asr_encoder_frontend.onnx": (470874651, 18803812),
    "qwen3_asr_encoder_backend.onnx": (120, 470874455),
}


def digest(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def parts(model):
    name = Path(model["path"]).name
    hashes = model.get("parts", [model["sha256"]])
    for i, checksum in enumerate(hashes):
        size = min(PART_SIZE, model["size"] - i * PART_SIZE)
        yield (f"{name}.part{i+1:02d}" if len(hashes) > 1 else name,
               i * PART_SIZE, size, checksum)


def _fetch(url, path, offset, size, total):
    saved = path.stat().st_size if path.exists() else 0
    if saved >= size:
        return
    start, end = offset + saved, offset + size - 1
    request = Request(url, headers={"Range": f"bytes={start}-{end}"})
    with urlopen(request, timeout=35) as source:
        if source.status == 206:
            if source.headers.get("Content-Range") != f"bytes {start}-{end}/{total}":
                raise OSError("服务器返回了错误的分段位置")
        elif source.status == 200 and size == total:
            saved = 0
        else:
            raise OSError("该源不支持分段下载")
        with path.open("ab" if saved else "wb") as dest:
            while block := source.read(1024 * 1024):
                dest.write(block)
                if dest.tell() // (64 * 1024**2) != saved // (64 * 1024**2):
                    print(f"  {path.name} {dest.tell() / size:.0%}", flush=True)
                saved = dest.tell()
    if path.stat().st_size != size:
        raise OSError("分段长度不符")


def _get_part(model, part, directory, source):
    name, offset, size, checksum = part
    path = directory / name
    urls = {**model["urls"], "github": MANIFEST["release"] + "/" + name}
    order = list(urls)
    if source in urls:
        order.remove(source)
        order.insert(0, source)
    for attempt in range(2):
        for site in order:
            try:
                if site == "github":
                    _fetch(urls[site], path, 0, size, size)
                else:
                    _fetch(urls[site], path, offset, size, model["size"])
                if path.stat().st_size == size and digest(path) == checksum:
                    print(f"  已校验 {name}", flush=True)
                    return path
                path.unlink()
                raise OSError("SHA-256 校验失败")
            except (OSError, HTTPException) as exc:
                print(f"  {site} / {name} 下载未完成，{exc}", flush=True)
        if attempt == 0:
            time.sleep(1)
    raise OSError(f"{name} 下载失败，已保留进度，可重新运行")


def _encoder_from_archive(target, cache, checksum):
    offset, length = _PACKED[target.name]
    compressed = cache / "encoder.deflate"
    print(f"从上游模型包提取 {target.name}，跳过 Q5 解码器")
    _fetch(_ARCHIVE, compressed, offset, length, 1951570656)
    combined = cache / "combined.tmp"
    try:
        decoder = zlib.decompressobj(-zlib.MAX_WBITS)
        with compressed.open("rb") as src, combined.open("wb") as dest:
            while block := src.read(1024 * 1024):
                dest.write(decoder.decompress(block))
            dest.write(decoder.flush())
        if not decoder.eof or digest(combined) != checksum:
            raise OSError("上游编码器校验失败")
    except (OSError, zlib.error) as exc:
        compressed.unlink()
        raise OSError(f"无法提取 {target.name}") from exc
    return combined


def install(model, root, source="auto"):
    target = root / model["path"]
    if target.exists():
        if target.stat().st_size == model["size"] and digest(target) == model["sha256"]:
            print(f"已具备 {target.name}")
        elif target.name == "qwen3_asr_llm.gguf" and target.stat().st_size != model["size"]:
            print(f"保留现有解码器 {target}。如需换成 Q8_0，请先将它移至备份目录。")
        else:
            raise OSError(f"现有文件校验不匹配，已保留 {target}。请移至备份目录后重试。")
        return
    cache = target.parent / (target.name + ".partial")
    cache.mkdir(parents=True, exist_ok=True)
    chunks = list(parts(model))
    print(f"下载 {target.name}（{model['size'] / 1e9:.2f} GB）", flush=True)
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(_get_part, model, part, cache, source) for part in chunks]
            for job in as_completed(jobs):
                job.result()
    except (OSError, HTTPException):
        if target.name not in _PACKED:
            raise
        combined = _encoder_from_archive(target, cache, model["sha256"])
    else:
        combined = cache / "combined.tmp"
        with combined.open("wb") as output:
            for name, *_ in chunks:
                with (cache / name).open("rb") as part:
                    shutil.copyfileobj(part, output, 1024 * 1024)
    if digest(combined) != model["sha256"]:
        raise OSError(f"{target.name} 整体校验失败")
    combined.replace(target)
    for name, *_ in chunks:
        (cache / name).unlink(missing_ok=True)
    (cache / "encoder.deflate").unlink(missing_ok=True)
    cache.rmdir()
    print(f"已安装 {target}")


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", nargs="?", choices=["all", "asr", "correction"], default="all")
    parser.add_argument("--source", choices=["auto", "modelscope", "huggingface", "github"], default="auto")
    opts = parser.parse_args(args)
    failed = False
    for model in MANIFEST["files"]:
        if opts.role in ("all", model["role"]):
            try:
                install(model, ROOT, opts.source)
            except (OSError, HTTPException) as exc:
                print(exc)
                failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
