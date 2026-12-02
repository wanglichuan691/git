# 文本提取层：把不同格式的文件转成纯文本。
# 支持 txt/md/html/json/csv/log（直接读）、pdf（pypdf）、
# docx（python-docx）、xlsx（openpyxl）；图片 OCR 留待后续。

import re
from pathlib import Path

# 单文件提取上限：防止超大文件撑爆内存与拖慢分析
MAX_EXTRACT_CHARS = 200_000
# xlsx 单表扫描上限：行 × 列，防止巨型表格拖死 worker
_MAX_SHEET_ROWS = 5000

_TEXT_EXTS = {"txt", "md", "markdown", "json", "csv", "log"}
_TAG_RE = re.compile(r"<[^>]+>")


def _ext(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def extract_text(path: Path, filename: str) -> str:
    """按扩展名提取纯文本；失败抛异常由调用方捕获。"""
    ext = _ext(filename)
    if ext in _TEXT_EXTS or ext in {"html", "htm"}:
        with path.open(encoding="utf-8", errors="replace") as stream:
            text = stream.read(MAX_EXTRACT_CHARS)
        return _TAG_RE.sub(" ", text) if ext in {"html", "htm"} else text
    if ext == "pdf":
        return _extract_pdf(path)
    if ext == "docx":
        return _extract_docx(path)
    if ext == "xlsx":
        return _extract_xlsx(path)
    raise ValueError(f"不支持的文件类型: {filename}")


def _extract_pdf(path: Path) -> str:
    from pypdf import PdfReader  # 延迟导入：不分析 PDF 时无需该依赖

    reader = PdfReader(str(path))
    parts = []
    # 页数上限：扫描版/超长文档后续走分块 Map-Reduce，这里先保护
    for page in reader.pages[:50]:
        parts.append(page.extract_text() or "")
        if sum(len(p) for p in parts) >= MAX_EXTRACT_CHARS:
            break
    return "\n".join(parts)[:MAX_EXTRACT_CHARS]


def _extract_docx(path: Path) -> str:
    import docx

    doc = docx.Document(str(path))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    # 表格内容也纳入（合同/财务类文档关键信息常在表格里）
    for table in doc.tables:
        for row in table.rows:
            parts.append(" ".join(cell.text for cell in row.cells))
    return "\n".join(parts)[:MAX_EXTRACT_CHARS]


def _extract_xlsx(path: Path) -> str:
    import openpyxl

    # 注意：blob 实体文件没有扩展名（按 SHA-256 命名），
    # openpyxl 按路径后缀校验格式会误拒——必须传文件对象跳过该检查。
    with open(path, "rb") as f:
        wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
        parts = []
        total = 0
        for sheet in wb.worksheets:
            parts.append(f"[{sheet.title}]")
            for i, row in enumerate(sheet.iter_rows(values_only=True)):
                if i >= _MAX_SHEET_ROWS:
                    parts.append("...（截断）")
                    break
                cells = [str(c) for c in row if c is not None]
                if cells:
                    parts.append(" ".join(cells))
                    total += sum(len(c) for c in cells)
                    if total >= MAX_EXTRACT_CHARS:
                        break
            if total >= MAX_EXTRACT_CHARS:
                break
        wb.close()
    return "\n".join(parts)[:MAX_EXTRACT_CHARS]
