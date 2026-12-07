"""Bounded Office-to-PDF conversion with a shared, content-addressed cache."""

import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

OFFICE_EXTENSIONS = frozenset({"doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "rtf"})
CACHE_VERSION = "office-v1"
MAX_INPUT_BYTES = 50 * 1024 * 1024
MAX_PDF_BYTES = 100 * 1024 * 1024
MAX_UNPACKED_BYTES = 256 * 1024 * 1024
_CACHE_BUDGET = 512 * 1024 * 1024
_CACHE_LIFETIME = 7 * 86400
_ZIP_PARTS = {"docx":"word/document.xml", "xlsx":"xl/workbook.xml", "pptx":"ppt/presentation.xml",
              "odt":"content.xml", "ods":"content.xml", "odp":"content.xml"}


class PreviewError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


@dataclass
class _Job:
    status: str = "queued"
    error: str = ""
    error_status: int = 422
    updated: float = 0


class PreviewManager:
    def __init__(self, blob_dir, cache_dir, *, converter=None, workers=2, timeout=60, max_jobs=32):
        self.blob_dir = Path(blob_dir)
        self.cache_dir = Path(cache_dir).resolve() / CACHE_VERSION
        self.converter = converter or os.environ.get("LIBREOFFICE_BIN", "soffice")
        self.timeout = timeout
        self.max_jobs = max_jobs
        self._jobs = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="office-preview")
        self._last_cleanup = 0

    def close(self):
        self._pool.shutdown(wait=True, cancel_futures=True)

    def request(self, sha256, filename, *, retry=False):
        if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise PreviewError(400, "无效的文件内容标识")
        if not isinstance(filename, str):
            raise PreviewError(400, "无效的文件名")
        extension = Path(filename).suffix.lower().lstrip(".")
        if extension not in OFFICE_EXTENSIONS:
            raise PreviewError(415, "该格式暂不支持 Office 预览")
        source = self.blob_dir / sha256
        if source.is_symlink() or not source.is_file():
            raise PreviewError(404, "找不到文件内容，请重新上传")
        if source.stat().st_size > MAX_INPUT_BYTES:
            raise PreviewError(413, "Office 在线预览支持 50 MiB 以内的文件")
        key = f"{sha256}.{extension}.pdf"
        target = self.cache_dir / key
        now = time.monotonic()
        with self._lock:
            if self._valid_pdf(target):
                os.utime(target, None)
                return {"status":"ready"}
            current = self._jobs.get(key)
            if current and current.status in {"queued", "converting"}:
                return {"status":current.status}
            if current and current.status == "failed" and not retry and now-current.updated < 60:
                raise PreviewError(current.error_status, current.error)
            if not shutil.which(self.converter):
                raise PreviewError(503, "Office 预览组件暂不可用，请稍后重试或下载查看")
            if sum(job.status in {"queued", "converting"} for job in self._jobs.values()) >= self.max_jobs:
                raise PreviewError(503, "Office 预览任务较多，请稍后重试")
            self._jobs = {name:job for name,job in self._jobs.items()
                          if job.status in {"queued", "converting"} or now-job.updated < 300}
            job = self._jobs[key] = _Job(updated=now)
            self._pool.submit(self._run, job, source, extension, target)
            return {"status":"queued"}

    @staticmethod
    def _valid_pdf(path):
        try:
            if path.is_symlink() or not 5 < path.stat().st_size <= MAX_PDF_BYTES:
                return False
            with path.open("rb") as stream:
                return stream.read(5) == b"%PDF-"
        except OSError:
            return False

    @staticmethod
    def _validate_document(path, extension):
        try:
            if extension in _ZIP_PARTS:
                with zipfile.ZipFile(path) as archive:
                    entries = archive.infolist()
                    if len(entries) > 20000 or sum(item.file_size for item in entries) > MAX_UNPACKED_BYTES:
                        raise PreviewError(413, "文档解压后过大，请下载查看")
                    if _ZIP_PARTS[extension] not in archive.namelist() or any(item.flag_bits & 1 for item in entries):
                        raise PreviewError(422, "文档损坏、格式不匹配或已加密，请下载查看")
            else:
                with path.open("rb") as stream:
                    header = stream.read(16)
                valid = header.startswith(b"{\\rtf") if extension == "rtf" else header.startswith(bytes.fromhex("d0cf11e0a1b11ae1"))
                if not valid:
                    raise PreviewError(422, "文档格式不匹配或文件已损坏，请下载查看")
        except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError) as exc:
            raise PreviewError(422, "无法读取此文档，请检查文件是否损坏或已加密") from exc

    def _convert(self, source, extension, target):
        self._validate_document(source, extension)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".convert-", dir=self.cache_dir) as folder:
            work = Path(folder)
            document = work / f"document.{extension}"
            shutil.copyfile(source, document)
            profile = work / "profile"
            (profile / "user").mkdir(parents=True)
            (profile / "user/registrymodifications.xcu").write_text(
                '<?xml version="1.0"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
                '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
                '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>'
                '<item oor:path="/org.openoffice.Office.Common/Load">'
                '<prop oor:name="UpdateDocMode" oor:op="fuse"><value>0</value></prop></item></oor:items>',
                encoding="utf-8",
            )
            command = [self.converter, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--nologo",
                       "--nodefault", "--norestore", "--convert-to", "pdf", "--outdir", str(work), str(document)]
            with (work / "converter.log").open("wb") as output:
                process = subprocess.Popen(command, cwd=work, stdout=output, stderr=output,
                                           start_new_session=True, env=dict(os.environ, SAL_USE_VCLPLUGIN="svp"))
                try:
                    code = process.wait(timeout=self.timeout)
                except subprocess.TimeoutExpired as exc:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise PreviewError(504, "Office 转换超时，请重试或下载查看") from exc
            pdf = work / "document.pdf"
            if code != 0 or not self._valid_pdf(pdf):
                raise PreviewError(422, "Office 转换失败，请确认文件可正常打开且未加密")
            os.replace(pdf, target)

    def _run(self, job, source, extension, target):
        with self._lock:
            job.status = "converting"
        try:
            self._convert(source, extension, target)
            status, message, code = "ready", "", 200
        except PreviewError as exc:
            status, message, code = "failed", str(exc), exc.status
        except Exception:
            status, message, code = "failed", "Office 预览暂不可用，请重试或下载查看", 503
        with self._lock:
            job.status, job.error, job.error_status, job.updated = status, message, code, time.monotonic()
            self._cleanup(target)

    def _cleanup(self, current):
        try:
            files = sorted(self.cache_dir.glob("*.pdf"), key=lambda path:path.stat().st_mtime)
            total = sum(path.stat().st_size for path in files)
            for path in files:
                if path == current:
                    continue
                size = path.stat().st_size
                if time.time()-path.stat().st_mtime > _CACHE_LIFETIME or total > _CACHE_BUDGET:
                    path.unlink(missing_ok=True)
                    total -= size
        except OSError:
            pass
