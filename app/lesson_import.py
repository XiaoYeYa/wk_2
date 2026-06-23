"""教案文件导入:把上传的 Markdown / Word / PDF 解析为 Markdown。

- Markdown/纯文本:直接读取。
- Word(.docx):python-docx 按文档顺序转换标题/段落/加粗/列表/表格,图片尽力
  提取并通过 save_image 回调落盘;Word 公式(OMML)无法可靠转 LaTeX,只计数提示。
- PDF:pdfplumber 提取纯文本;若已配置 LLM,用轻模型整理为结构化 Markdown
  (实验性),否则原样返回文本并提示。
所有解析失败都降级为 notices 提示而不是抛错,保证"能导入就先导入"。
"""
from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path

SUPPORTED = (".md", ".markdown", ".txt", ".docx", ".pdf")

PDF_RESTRUCTURE_PROMPT = (
    "下面是从一份教案 PDF 中提取的纯文本。请把它整理为结构良好的 Markdown:"
    "识别标题层级(#/##/###)、列表、表格;数学公式用 $...$ 或 $$...$$ 包裹;"
    "保留原文内容与顺序,不要增删实质内容,不要任何解释,直接输出 Markdown。\n\n"
)


def guess_title(markdown: str, filename: str) -> str:
    m = re.search(r"^#{1,2}\s+(.+?)\s*$", markdown or "", re.M)
    if m:
        return m.group(1).strip()[:60]
    return Path(filename).stem[:60] or "导入的教案"


def import_file(filename: str, data: bytes, save_image=None) -> dict:
    """返回 {ok, title, markdown, content_type, notices:[str]}。"""
    ext = Path(filename).suffix.lower()
    if ext in (".md", ".markdown", ".txt"):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("gbk", errors="replace")
        return {"ok": True, "markdown": text, "content_type": "markdown",
                "title": guess_title(text, filename), "notices": []}
    if ext == ".docx":
        return _import_docx(filename, data, save_image)
    if ext == ".pdf":
        return _import_pdf(filename, data)
    return {"ok": False, "markdown": "", "content_type": "", "title": "",
            "notices": [f"暂不支持 {ext or '该'} 格式,请上传 " + " / ".join(SUPPORTED)]}


# ----------------------------------------------------------------- Word

def _runs_to_md(para) -> str:
    parts = []
    for run in para.runs:
        t = run.text
        if not t:
            continue
        if run.bold:
            t = f"**{t}**"
        elif run.italic:
            t = f"*{t}*"
        parts.append(t)
    return "".join(parts).strip()


def _heading_level(style_name: str) -> int | None:
    m = re.match(r"(?:Heading|标题)\s*([1-6])", style_name or "")
    if m:
        return min(int(m.group(1)), 4)
    if (style_name or "").lower() in ("title", "标题"):
        return 1
    return None


def _para_images(para, doc, save_image, notices: list) -> list[str]:
    """提取段落内嵌图片为 markdown(需要 save_image(blob, ext) → url 回调)。"""
    urls = []
    if save_image is None:
        return urls
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
    for blip in para._p.findall(".//a:blip", ns):
        rid = blip.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed")
        part = doc.part.related_parts.get(rid) if rid else None
        if part is None:
            continue
        ext = Path(part.partname or "img.png").suffix.lstrip(".") or "png"
        try:
            urls.append(save_image(part.blob, ext))
        except Exception as e:  # noqa: BLE001 —— 单张图失败不影响整体导入
            notices.append(f"一张图片提取失败:{e}")
    return urls


def _table_to_md(table) -> str:
    rows = []
    for r in table.rows:
        rows.append([" ".join(cell.text.split()) for cell in r.cells])
    if not rows:
        return ""
    head = rows[0]
    lines = ["| " + " | ".join(head) + " |",
             "| " + " | ".join("---" for _ in head) + " |"]
    for r in rows[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def _import_docx(filename: str, data: bytes, save_image) -> dict:
    try:
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError:
        return {"ok": False, "markdown": "", "content_type": "", "title": "",
                "notices": ["服务器未安装 python-docx,无法解析 Word:pip install python-docx"]}
    notices: list[str] = []
    try:
        doc = docx.Document(BytesIO(data))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "markdown": "", "content_type": "", "title": "",
                "notices": [f"Word 文件解析失败:{e}"]}
    lines: list[str] = []
    math_count = 0
    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            para = Paragraph(child, doc)
            math_count += len(child.findall(
                ".//{http://schemas.openxmlformats.org/officeDocument/2006/math}oMath"))
            text = _runs_to_md(para)
            level = _heading_level(getattr(para.style, "name", ""))
            imgs = _para_images(para, doc, save_image, notices)
            if level and text:
                lines.append("#" * level + " " + text)
            elif "List" in (getattr(para.style, "name", "") or "") and text:
                lines.append("- " + text)
            elif text:
                lines.append(text)
            for url in imgs:
                lines.append(f"![图片]({url})")
        elif tag == "tbl":
            md = _table_to_md(Table(child, doc))
            if md:
                lines.append(md)
    markdown = "\n\n".join(lines).strip()
    if math_count:
        notices.append(f"检测到 {math_count} 处 Word 公式,无法自动转换,"
                       f"请在编辑器中用 $...$ 手动补写。")
    if not markdown:
        notices.append("未能从文档中提取到内容。")
    return {"ok": bool(markdown), "markdown": markdown, "content_type": "docx",
            "title": guess_title(markdown, filename), "notices": notices}


# ----------------------------------------------------------------- PDF(LLM 辅助,实验性)

PDF_TEXT_LIMIT = 9000


def _import_pdf(filename: str, data: bytes) -> dict:
    try:
        import pdfplumber
    except ImportError:
        return {"ok": False, "markdown": "", "content_type": "", "title": "",
                "notices": ["服务器未安装 pdfplumber,无法解析 PDF:pip install pdfplumber"]}
    notices: list[str] = []
    try:
        with pdfplumber.open(BytesIO(data)) as pdf:
            pages = [(p.extract_text() or "") for p in pdf.pages]
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "markdown": "", "content_type": "", "title": "",
                "notices": [f"PDF 解析失败:{e}"]}
    text = "\n\n".join(t for t in pages if t.strip()).strip()
    if not text:
        return {"ok": False, "markdown": "", "content_type": "", "title": "",
                "notices": ["PDF 中没有可提取的文本(可能是扫描件),暂不支持 OCR。"]}
    if len(text) > PDF_TEXT_LIMIT:
        text = text[:PDF_TEXT_LIMIT]
        notices.append(f"PDF 文本过长,仅处理前 {PDF_TEXT_LIMIT} 字,其余请手动补充。")

    from app.core.llm_client import LLMClient
    client = LLMClient()
    if client.configured:
        try:
            md = "".join(client.chat_stream(
                [{"role": "user", "content": PDF_RESTRUCTURE_PROMPT + text}])).strip()
            if md:
                notices.append("已用 AI 把 PDF 文本整理为 Markdown(实验性),请校对后再发布。")
                return {"ok": True, "markdown": md, "content_type": "pdf",
                        "title": guess_title(md, filename), "notices": notices}
            notices.append("AI 整理返回为空,降级为纯文本导入。")
        except Exception as e:  # noqa: BLE001
            notices.append(f"AI 整理失败({e}),降级为纯文本导入。")
    else:
        notices.append("未配置 LLM,PDF 仅提取纯文本;配置后可自动整理为结构化 Markdown。")
    return {"ok": True, "markdown": text, "content_type": "pdf",
            "title": guess_title(text, filename), "notices": notices}
