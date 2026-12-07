import hashlib
import os
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from ai_service.preview import CACHE_VERSION, MAX_INPUT_BYTES, PreviewError, PreviewManager


class OfficePreviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.blobs = self.root / "blobs"
        self.blobs.mkdir()
        self.converter = self.root / "converter"
        self.calls = self.root / "calls"
        self.make_converter()
        self.manager = PreviewManager(self.blobs, self.root / "cache", converter=str(self.converter), timeout=2)
        self.addCleanup(self.manager.close)

    def make_converter(self, code=None):
        self.converter.write_text(
            f"#!{sys.executable}\nimport pathlib,sys,time\n"
            + f"with open({str(self.calls)!r}, 'a') as log: log.write('call\\n')\n"
            + (code or "time.sleep(.1)\npathlib.Path(sys.argv[-1]).with_suffix('.pdf').write_bytes(b'%PDF-1.4 converted content')\n")
        )
        self.converter.chmod(0o755)

    def document(self, content="fixture", extension="docx"):
        source = self.root / f"source.{extension}"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("word/document.xml", content)
        data = source.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        (self.blobs / digest).write_bytes(data)
        return digest

    def wait(self, digest, name="document.docx"):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            result = self.manager.request(digest, name)
            if result["status"] == "ready":
                return result
            time.sleep(.01)
        self.fail("preview never finished")

    def test_concurrent_requests_convert_once_and_cache_survives_service_restart(self):
        digest = self.document()
        with ThreadPoolExecutor(max_workers=12) as executor:
            results = list(executor.map(lambda _: self.manager.request(digest, "document.DOCX"), range(20)))
        self.assertTrue(all(item["status"] in {"queued", "converting", "ready"} for item in results))
        self.wait(digest)
        self.assertEqual(self.calls.read_text().splitlines(), ["call"])
        self.manager.close()
        self.manager = PreviewManager(self.blobs, self.root / "cache", converter="not-installed")
        self.addCleanup(self.manager.close)
        self.assertEqual(self.manager.request(digest, "renamed.docx"), {"status":"ready"})
        self.assertEqual(self.calls.read_text().splitlines(), ["call"])
        self.assertFalse(list((self.root / "cache" / CACHE_VERSION).glob(".convert-*")))

    def test_changed_content_gets_an_independent_pdf(self):
        first, second = self.document("first"), self.document("second")
        self.manager.request(first, "same.docx")
        self.wait(first)
        self.manager.request(second, "same.docx")
        self.wait(second)
        self.assertEqual(len(self.calls.read_text().splitlines()), 2)
        self.assertEqual(len(list((self.root / "cache" / CACHE_VERSION).glob("*.pdf"))), 2)

    def test_invalid_identifiers_missing_files_and_unsupported_formats_are_rejected(self):
        for digest, filename, expected in [("../escape", "file.docx", 400),
                ("a"*64, "file.docx", 404), (self.document(), "file.exe", 415)]:
            with self.subTest(expected=expected), self.assertRaises(PreviewError) as caught:
                self.manager.request(digest, filename)
            self.assertEqual(caught.exception.status, expected)
        self.assertFalse(self.calls.exists())

    def test_corrupt_office_file_is_reported_and_retry_can_reconvert(self):
        digest = self.document()
        (self.blobs / digest).write_bytes(b"not a zip document")
        self.manager.request(digest, "file.docx")
        with self.assertRaises(PreviewError) as caught:
            self.wait(digest)
        self.assertEqual(caught.exception.status, 422)
        self.assertFalse(self.calls.exists())
        self.document()
        with self.assertRaises(PreviewError):
            self.manager.request(digest, "file.docx")
        self.manager.request(digest, "file.docx", retry=True)
        self.wait(digest)

    def test_size_limit_and_symlinks_are_rejected_before_conversion(self):
        digest = self.document()
        with (self.blobs / digest).open("wb") as output:
            output.truncate(MAX_INPUT_BYTES + 1)
        with self.assertRaises(PreviewError) as caught:
            self.manager.request(digest, "file.docx")
        self.assertEqual(caught.exception.status, 413)
        (self.blobs / digest).unlink()
        (self.blobs / digest).symlink_to(self.root / "source.docx")
        with self.assertRaises(PreviewError) as caught:
            self.manager.request(digest, "file.docx")
        self.assertEqual(caught.exception.status, 404)
        self.assertFalse(self.calls.exists())

    def test_failed_conversion_does_not_publish_partial_pdf(self):
        digest = self.document()
        self.make_converter("pathlib.Path(sys.argv[-1]).with_suffix('.pdf').write_bytes(b'incomplete')\nsys.exit(1)\n")
        self.manager.request(digest, "file.docx")
        with self.assertRaises(PreviewError) as caught:
            self.wait(digest)
        self.assertEqual(caught.exception.status, 422)
        self.assertFalse(list((self.root / "cache" / CACHE_VERSION).glob("*.pdf")))
        self.assertFalse(list((self.root / "cache" / CACHE_VERSION).glob(".convert-*")))

    def test_timeout_terminates_converter_and_releases_job(self):
        digest = self.document()
        self.make_converter("time.sleep(10)\n")
        self.manager.timeout = .1
        self.manager.request(digest, "file.docx")
        with self.assertRaises(PreviewError) as caught:
            self.wait(digest)
        self.assertEqual(caught.exception.status, 504)
        self.assertFalse(list((self.root / "cache" / CACHE_VERSION).glob(".convert-*")))
        self.make_converter()
        self.manager.timeout = 2
        self.manager.request(digest, "file.docx", retry=True)
        self.wait(digest)

    def test_queue_limit_returns_retryable_error(self):
        started, release = threading.Event(), threading.Event()
        def convert(*args):
            started.set()
            release.wait(3)
        self.addCleanup(release.set)
        self.manager.max_jobs = 1
        with patch.object(self.manager, "_convert", side_effect=convert):
            self.manager.request(self.document("first"), "file.docx")
            self.assertTrue(started.wait(1))
            with self.assertRaises(PreviewError) as caught:
                self.manager.request(self.document("second"), "file.docx")
            self.assertEqual(caught.exception.status, 503)
            release.set()


if __name__ == "__main__":
    unittest.main()
