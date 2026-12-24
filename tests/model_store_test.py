"""下载断点、哈希校验与合并，使用本地模拟数据。"""
import hashlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from core.tools import model_store


class ModelStoreTest(TestCase):
    def test_resume_at_absolute_offset(self):
        with TemporaryDirectory() as temp:
            path = Path(temp, "part02")
            path.write_bytes(b"ab")
            response = io.BytesIO(b"cd")
            response.status = 206
            response.headers = {"Content-Range": "bytes 6-7/10"}
            with patch.object(model_store, "urlopen", return_value=response) as fetch:
                model_store._fetch("https://example.org/model", path, 4, 4, 10)
            self.assertEqual(fetch.call_args.args[0].get_header("Range"), "bytes=6-7")
            self.assertEqual(path.read_bytes(), b"abcd")

    def test_bad_mirror_falls_back_and_assembles_in_order(self):
        def checksum(x):
            return hashlib.sha256(x).hexdigest()

        model = dict(path="model.gguf", size=5, sha256=checksum(b"abcde"),
                     parts=[checksum(b"abc"), checksum(b"de")],
                     urls={"modelscope": "first", "huggingface": "second"})

        def fetch(url, path, offset, size, total):
            source = b"xxxxx" if url == "first" else b"abcde"
            path.write_bytes(source[offset:offset + size])

        with TemporaryDirectory() as temp, patch.object(model_store, "PART_SIZE", 3), \
                patch.object(model_store, "_fetch", side_effect=fetch):
            root = Path(temp)
            model_store.install(model, root)
            self.assertEqual((root / "model.gguf").read_bytes(), b"abcde")
            self.assertFalse((root / "model.gguf.partial").exists())
