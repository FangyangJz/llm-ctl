import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import HTTPException

from web import catalog


class TestCatalog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    @patch("web.catalog.fetch")
    def test_search_update_dates(self, fetch):
        date = "2026-12-08T06:25:25Z"
        fetch.return_value = [{"id": "org/model", "lastModified": date, "downloads": 0}]
        result = catalog.search("hf", "model")[0]
        self.assertIn("lastModified", fetch.call_args.kwargs["expand"])
        self.assertEqual(result["updated_at"], date)
        self.assertEqual(result["downloads"], 0)
        fetch.return_value = {"data": {"models": [{"id": "org/model", "last_modified": date}]}}
        self.assertEqual(catalog.search("ms", "model")[0]["updated_at"], date)
        fetch.return_value = []
        self.assertIsNone(catalog.search("hf", "org/model")[0]["updated_at"])

    def test_pause_and_resume(self):
        data = b"a" * 600000
        file = dict(size=len(data), sha=hashlib.sha256(data).hexdigest())
        part = self.root / ".model.part"
        ranges = []

        def serve(request):
            offset = int(request.headers["Range"][6:-1])
            ranges.append(offset)
            return httpx.Response(206, content=data[offset:],
                                  headers={"Content-Range": f"bytes {offset}-599999/600000"})

        def pause(_):
            raise catalog.Paused

        with httpx.Client(transport=httpx.MockTransport(serve)) as client:
            with self.assertRaises(catalog.Paused):
                catalog.transfer(client, "https://example.org/model", part, file, pause)
            catalog.transfer(client, "https://example.org/model", part, file, lambda n: None)
        self.assertEqual(ranges, [0, 524288])
        self.assertEqual(part.read_bytes(), data)

    def test_no_range_and_corruption(self):
        part = self.root / "x"
        part.write_bytes(b"ab")
        with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"abc"))) as client:
            catalog.transfer(client, "https://example.org/model", part, {"size": 3}, lambda n: None)
            self.assertEqual(part.read_bytes(), b"abc")
            with self.assertRaises(ValueError):
                catalog.transfer(client, "https://example.org/model", part, {"size": 3, "sha": "bad"}, lambda n: None)
            self.assertFalse(part.exists())

    def test_manifest(self):
        model = catalog.Model(source="hf", repo="test/model")
        rows = [{"rfilename": name, "size": 2} for name in
                ("../outside.py", "other/model.safetensors", "config.json", "model.safetensors")]
        with patch.object(catalog, "fetch", return_value={"sha": "abc", "siblings": rows}):
            self.assertEqual(catalog.manifest(model)["total"], 4)
            rows.pop()
            with self.assertRaises(HTTPException):
                catalog.manifest(model)

    def test_missing_shard(self):
        (self.root / "config.json").write_text("{}")
        (self.root / "a.safetensors").write_bytes(b"abc")
        (self.root / "model.safetensors.index.json").write_text(json.dumps(
            {"weight_map": {"a": "a.safetensors", "b": "b.safetensors"}}))
        self.assertIsNone(catalog.inventory(self.root))
        (self.root / "b.safetensors").write_bytes(b"def")
        self.assertEqual(catalog.inventory(self.root), 6)
