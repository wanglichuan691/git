"""Small real Office documents for integration and browser tests."""
from io import BytesIO
from pathlib import Path
import zipfile


def office_documents():
    from docx import Document
    from openpyxl import Workbook

    word = Document()
    word.add_heading("TinyDrive Office Preview", 0)
    word.add_paragraph("中文预览验收：文档内容应完整显示。项目代号：青松。")
    word.add_paragraph("Document conversion must preserve this text: OFFICE_PREVIEW_OK.")
    table = word.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "项目"
    table.cell(0, 1).text = "状态"
    table.cell(1, 0).text = "真实预览"
    table.cell(1, 1).text = "通过"
    data = BytesIO()
    word.save(data)
    documents = {"验收文档.DOCX":data.getvalue()}

    book = Workbook()
    sheet = book.active
    sheet.title = "验收表"
    sheet.append(["TinyDrive Excel Preview", "中文验收", "数量"])
    sheet.append(["OFFICE_PREVIEW_OK", "青松", 12])
    sheet.append(["自动计算", "", "=SUM(C2,8)"])
    sheet.column_dimensions["A"].width = 32
    sheet.column_dimensions["B"].width = 20
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    data = BytesIO()
    book.save(data)
    documents["验收表格.xlsx"] = data.getvalue()

    data = BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '''<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>
<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>
</Types>''')
        archive.writestr("_rels/.rels", '''<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>
</Relationships>''')
        archive.writestr("ppt/presentation.xml", '''<?xml version="1.0" encoding="UTF-8"?>
<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst><p:sldSz cx="9144000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/>
</p:presentation>''')
        archive.writestr("ppt/_rels/presentation.xml.rels", '''<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>
</Relationships>''')
        archive.writestr("ppt/slides/slide1.xml", '''<?xml version="1.0" encoding="UTF-8"?>
<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:spTree>
<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>
<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>
<p:spPr><a:xfrm><a:off x="600000" y="600000"/><a:ext cx="8000000" cy="4000000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>
<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="zh-CN" sz="2800"/><a:t>TinyDrive PPT Preview</a:t></a:r></a:p>
<a:p><a:r><a:rPr lang="zh-CN" sz="2000"/><a:t>中文演示文稿验收：青松</a:t></a:r></a:p>
<a:p><a:r><a:rPr sz="2000"/><a:t>OFFICE_PREVIEW_OK</a:t></a:r></a:p></p:txBody></p:sp>
</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>''')
    documents["验收演示.pptx"] = data.getvalue()
    documents["验收富文本.rtf"] = br"{\rtf1\ansi TinyDrive RTF Preview\par OFFICE_PREVIEW_OK}"
    odf_bodies = {
        "odt": ("text", '<office:text><text:p>OFFICE_PREVIEW_OK 中文预览：青松</text:p></office:text>'),
        "ods": ("spreadsheet", '<office:spreadsheet><table:table table:name="验收表"><table:table-row>'
                '<table:table-cell office:value-type="string"><text:p>OFFICE_PREVIEW_OK 中文预览：青松</text:p>'
                '</table:table-cell></table:table-row></table:table></office:spreadsheet>'),
        "odp": ("presentation", '<office:presentation><draw:page draw:name="验收幻灯片"><draw:frame '
                'svg:x="1cm" svg:y="1cm" svg:width="24cm" svg:height="12cm"><draw:text-box>'
                '<text:p>OFFICE_PREVIEW_OK 中文预览：青松</text:p></draw:text-box></draw:frame>'
                '</draw:page></office:presentation>'),
    }
    for extension, (kind, body) in odf_bodies.items():
        mime = f"application/vnd.oasis.opendocument.{kind}"
        data = BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("mimetype", mime)
            archive.writestr("META-INF/manifest.xml", f'''<?xml version="1.0" encoding="UTF-8"?>
<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">
<manifest:file-entry manifest:full-path="/" manifest:media-type="{mime}"/>
<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>
</manifest:manifest>''')
            archive.writestr("content.xml", f'''<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"
xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" office:version="1.2">
<office:body>{body}</office:body></office:document-content>''')
        documents[f"验收开放文档.{extension}"] = data.getvalue()
    return documents


if __name__ == "__main__":
    import sys
    target = Path(sys.argv[1])
    target.mkdir(parents=True, exist_ok=True)
    for name, content in office_documents().items():
        (target / name).write_bytes(content)
        print(name)
