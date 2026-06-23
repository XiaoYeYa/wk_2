"""教案 PDF 后端导出。

把教案 Markdown 渲染成可下载的 PDF（不再依赖浏览器打印）。

设计取舍:
- 用 reportlab(纯 Python,跨平台,Windows 免装系统库)做排版,中文用其内置
  CID 字体 STSong-Light,无需外部字体文件。
- LaTeX 公式用 pylatexenc 转成可读的 Unicode 文本,上/下标再用 reportlab 的
  <super>/<sub> 标记,既不依赖浏览器/Node,也能保留基本数学排版。
- 教案里的 `【题目:id】` / `【知识点:名称】` 引用在 PDF 里渲染为醒目文字,并把
  被引用的知识点解释与题目原文(含参考解答)附在文末,使导出件自洽。
"""
from __future__ import annotations

import html
import io
import os
import re

from pylatexenc.latex2text import LatexNodes2Text
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.lib.fonts import addMapping
from reportlab.platypus import (
    HRFlowable, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table,
    TableStyle,
)

CJK_FONT = "STSong-Light"
# 数学/符号字体:内置 CJK CID 字体对部分数学符号(·、⊂、⇒、∀、∃、∘、⋯ 等)
# 缺字形会渲染成空白,故公式片段改用随包附带的 DejaVu Sans(数学/希腊字母覆盖完整)。
MATH_FONT = "DejaVuSans"
_FONTS_DIR = os.path.join(os.path.dirname(__file__), "assets", "fonts")
_FONT_READY = False

# 需要落在 CJK 字体上的字符(中文及全角标点),其余在公式里交给数学字体。
_CJK_RE = re.compile(r"[\u2e80-\u303f\u3040-\u33ff\u3400-\u4dbf\u4e00-\u9fff"
                     r"\uf900-\ufaff\uff00-\uffef]")


def _ensure_font() -> None:
    """注册中文 CID 字体 + 随包数学字体,并把粗/斜体映射回各自字体。"""
    global _FONT_READY
    if _FONT_READY:
        return
    pdfmetrics.registerFont(UnicodeCIDFont(CJK_FONT))
    for bold in (0, 1):
        for italic in (0, 1):
            addMapping(CJK_FONT, bold, italic, CJK_FONT)
    regular = os.path.join(_FONTS_DIR, "DejaVuSans.ttf")
    bold_ttf = os.path.join(_FONTS_DIR, "DejaVuSans-Bold.ttf")
    pdfmetrics.registerFont(TTFont(MATH_FONT, regular))
    if os.path.exists(bold_ttf):
        pdfmetrics.registerFont(TTFont(MATH_FONT + "-Bold", bold_ttf))
        addMapping(MATH_FONT, 1, 0, MATH_FONT + "-Bold")
        addMapping(MATH_FONT, 1, 1, MATH_FONT + "-Bold")
    _FONT_READY = True


# ----------------------------------------------------------------- 数学公式

_SUP = "\ue020"
_SUB = "\ue021"
_TOKEN_OPEN = "\ue022"
_TOKEN_CLOSE = "\ue023"

_TEX_CLEAN = [
    (re.compile(r"\\(?:displaystyle|textstyle|scriptstyle|limits|nolimits)\b"), ""),
    (re.compile(r"\\left\b"), ""),
    (re.compile(r"\\right\b"), ""),
    (re.compile(r"\\[,;:!> ]"), " "),
    (re.compile(r"\\quad\b"), "  "),
    (re.compile(r"\\qquad\b"), "    "),
    (re.compile(r"\\[tdc]frac\b"), r"\\frac"),
]

_L2T = LatexNodes2Text(math_mode="text", keep_comments=False)


def _clean_tex(tex: str) -> str:
    for pat, repl in _TEX_CLEAN:
        tex = pat.sub(repl, tex)
    return tex


def _read_group(s: str, i: int) -> tuple[str, int]:
    """读取位置 i(应为 '{' 或单个字符/命令)处的一个"组",返回(内容, 新位置)。"""
    if i >= len(s):
        return "", i
    if s[i] == "{":
        depth, j = 0, i
        while j < len(s):
            if s[j] == "{":
                depth += 1
            elif s[j] == "}":
                depth -= 1
                if depth == 0:
                    return s[i + 1:j], j + 1
            j += 1
        return s[i + 1:], len(s)
    if s[i] == "\\":  # 一个 LaTeX 命令(如 \alpha)整体作为组
        j = i + 1
        while j < len(s) and (s[j].isalpha()):
            j += 1
        return s[i:max(j, i + 1)], max(j, i + 1)
    return s[i], i + 1


def _extract_scripts(tex: str) -> tuple[str, list[tuple[str, str]]]:
    """把 ^组 / _组 抽成占位符,返回(剩余文本, [(SUP/SUB, 渲染后的内层 rml)])。"""
    out: list[str] = []
    parts: list[tuple[str, str]] = []
    i = 0
    while i < len(tex):
        ch = tex[i]
        if ch in "^_":
            inner, j = _read_group(tex, i + 1)
            kind = _SUP if ch == "^" else _SUB
            parts.append((kind, _render_math(inner)))
            out.append(f"{_TOKEN_OPEN}{len(parts) - 1}{_TOKEN_CLOSE}")
            i = j
        else:
            out.append(ch)
            i += 1
    return "".join(out), parts


def _math_font_runs(text: str) -> str:
    """转义并按字符切分:CJK 用内置中文字体,其余(数学/拉丁/希腊)用 DejaVu。"""
    out, run, run_cjk = [], [], False

    def flush() -> None:
        if not run:
            return
        seg = html.escape("".join(run))
        out.append(seg if run_cjk else f'<font face="{MATH_FONT}">{seg}</font>')
        run.clear()

    for ch in text:
        is_cjk = bool(_CJK_RE.match(ch))
        if run and is_cjk != run_cjk:
            flush()
        run_cjk = is_cjk
        run.append(ch)
    flush()
    return "".join(out)


def _render_math(tex: str) -> str:
    """单段 LaTeX → reportlab Paragraph 内联标记(已做 XML 转义)。"""
    tex = _clean_tex((tex or "").strip())
    if not tex:
        return ""
    stripped, parts = _extract_scripts(tex)
    try:
        text = _L2T.latex_to_text(stripped)
    except Exception:
        text = stripped.replace("{", "").replace("}", "").replace("\\", "")

    token_re = re.compile(re.escape(_TOKEN_OPEN) + r"(\d+)" + re.escape(_TOKEN_CLOSE))
    out, last = [], 0
    for m in token_re.finditer(text):
        out.append(_math_font_runs(text[last:m.start()]))
        kind, inner = parts[int(m.group(1))]
        tag = "super" if kind == _SUP else "sub"
        out.append(f"<{tag}>{inner}</{tag}>")
        last = m.end()
    out.append(_math_font_runs(text[last:]))
    return "".join(out).replace("\n", " ").strip()


# ----------------------------------------------------------------- 内联 Markdown

_M_OPEN = "\ue010"
_M_CLOSE = "\ue011"

REF_QUESTION = re.compile(r"【题目[:：]\s*([A-Za-z0-9_\-]+)\s*】")
REF_KNOWLEDGE = re.compile(r"【知识点[:：]\s*([^】\n]{1,40}?)\s*】")
INLINE_MATH = re.compile(r"\$([^$\n]+?)\$|\\\(([\s\S]+?)\\\)")


def _inline(text: str, qmap: dict[str, str]) -> str:
    """一段纯文本 → reportlab 内联 rml(处理公式/引用/粗斜体/代码/高亮/链接)。"""
    tokens: list[str] = []

    def _stash(rml: str) -> str:
        tokens.append(rml)
        return f"{_M_OPEN}{len(tokens) - 1}{_M_CLOSE}"

    def _math_sub(m: re.Match) -> str:
        return _stash(_render_math(m.group(1) if m.group(1) is not None else m.group(2)))
    text = INLINE_MATH.sub(_math_sub, text)

    def _q_sub(m: re.Match) -> str:
        ex_no = qmap.get(m.group(1))
        label = f"题目 {ex_no}" if ex_no else f"题目 {m.group(1)}"
        return _stash(f'<font color="#1d4ed8">〔{html.escape(label)}〕</font>')
    text = REF_QUESTION.sub(_q_sub, text)

    def _k_sub(m: re.Match) -> str:
        return _stash(f'<font color="#0f766e">〔知识点：{html.escape(m.group(1).strip())}〕</font>')
    text = REF_KNOWLEDGE.sub(_k_sub, text)

    text = html.escape(text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
                  r'<link href="\2" color="#1d4ed8">\1</link>', text)
    text = re.sub(r"`([^`]+)`", r'<font face="Courier">\1</font>', text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<!\*)\*([^*\n]+?)\*(?!\*)", r"<i>\1</i>", text)
    text = re.sub(r"==([^=\n]+?)==", r'<font backColor="#fff3a3">\1</font>', text)

    def _restore(m: re.Match) -> str:
        return tokens[int(m.group(1))]
    text = re.sub(re.escape(_M_OPEN) + r"(\d+)" + re.escape(_M_CLOSE), _restore, text)
    return text


# ----------------------------------------------------------------- 样式

def _styles() -> dict[str, ParagraphStyle]:
    base = dict(fontName=CJK_FONT, wordWrap="CJK", alignment=TA_LEFT)
    return {
        "title": ParagraphStyle("lp_title", fontSize=20, leading=28, spaceAfter=4,
                                 textColor=colors.HexColor("#111827"), **base),
        "meta": ParagraphStyle("lp_meta", fontSize=9, leading=14, spaceAfter=10,
                                textColor=colors.HexColor("#6b7280"), **base),
        "body": ParagraphStyle("lp_body", fontSize=10.5, leading=17, spaceAfter=7,
                               textColor=colors.HexColor("#1f2937"), **base),
        "h1": ParagraphStyle("lp_h1", fontSize=16, leading=23, spaceBefore=12,
                             spaceAfter=6, textColor=colors.HexColor("#111827"), **base),
        "h2": ParagraphStyle("lp_h2", fontSize=13.5, leading=20, spaceBefore=10,
                             spaceAfter=5, textColor=colors.HexColor("#1f2937"), **base),
        "h3": ParagraphStyle("lp_h3", fontSize=12, leading=18, spaceBefore=8,
                             spaceAfter=4, textColor=colors.HexColor("#374151"), **base),
        "h4": ParagraphStyle("lp_h4", fontSize=11, leading=17, spaceBefore=6,
                             spaceAfter=3, textColor=colors.HexColor("#374151"), **base),
        "quote": ParagraphStyle("lp_quote", fontSize=10, leading=16, spaceAfter=6,
                                leftIndent=10, textColor=colors.HexColor("#4b5563"),
                                backColor=colors.HexColor("#f3f4f6"),
                                borderPadding=(5, 6, 5, 8), **base),
        "math": ParagraphStyle("lp_math", fontSize=11.5, leading=19, spaceBefore=4,
                               spaceAfter=8, alignment=TA_CENTER, fontName=CJK_FONT,
                               wordWrap="CJK", textColor=colors.HexColor("#111827")),
        "li": ParagraphStyle("lp_li", fontSize=10.5, leading=17,
                             textColor=colors.HexColor("#1f2937"), **base),
        "cell": ParagraphStyle("lp_cell", fontSize=9.5, leading=14,
                               textColor=colors.HexColor("#1f2937"), **base),
    }


# ----------------------------------------------------------------- Markdown 解析

_HEADING = re.compile(r"^(#{1,4})\s+(.*?)\s*#*\s*$")
_HR = re.compile(r"^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$")
_ULI = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_OLI = re.compile(r"^(\s*)(\d+)[.)]\s+(.*)$")
_BLOCK_MATH = re.compile(r"\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]")
_BLOCKMATH_TOKEN = re.compile(r"^@@BLOCKMATH(\d+)@@$")


def _is_table_row(line: str) -> bool:
    s = line.strip()
    return s.startswith("|") and s.count("|") >= 2


def _is_table_divider(line: str) -> bool:
    s = line.strip().strip("|")
    cells = [c.strip() for c in s.split("|")]
    return bool(cells) and all(re.fullmatch(r":?-{1,}:?", c or "") for c in cells)


def _split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _markdown_flowables(markdown: str, st: dict, qmap: dict[str, str]) -> list:
    block_math: list[str] = []

    def _bm(m: re.Match) -> str:
        block_math.append(m.group(1) if m.group(1) is not None else m.group(2))
        return f"\n@@BLOCKMATH{len(block_math) - 1}@@\n"
    src = _BLOCK_MATH.sub(_bm, markdown or "")

    lines = src.split("\n")
    flow: list = []
    para: list[str] = []
    i, n = 0, len(lines)

    def flush_para() -> None:
        if para:
            text = " ".join(s.strip() for s in para).strip()
            para.clear()
            if text:
                flow.append(Paragraph(_inline(text, qmap), st["body"]))

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            flush_para()
            i += 1
            continue

        bm = _BLOCKMATH_TOKEN.match(stripped)
        if bm:
            flush_para()
            rml = _render_math(block_math[int(bm.group(1))])
            flow.append(Paragraph(rml or "&nbsp;", st["math"]))
            i += 1
            continue

        mh = _HEADING.match(line)
        if mh:
            flush_para()
            level = len(mh.group(1))
            flow.append(Paragraph(_inline(mh.group(2), qmap), st[f"h{level}"]))
            if level == 1:
                flow.append(HRFlowable(width="100%", thickness=0.6, spaceBefore=2,
                                       spaceAfter=6, color=colors.HexColor("#d1d5db")))
            i += 1
            continue

        if _HR.match(line):
            flush_para()
            flow.append(HRFlowable(width="100%", thickness=0.5, spaceBefore=4,
                                   spaceAfter=8, color=colors.HexColor("#e5e7eb")))
            i += 1
            continue

        if stripped.startswith(">"):
            flush_para()
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            flow.append(Paragraph(_inline(" ".join(b.strip() for b in buf), qmap),
                                  st["quote"]))
            continue

        if _is_table_row(line) and i + 1 < n and _is_table_divider(lines[i + 1]):
            flush_para()
            header = _split_row(line)
            i += 2
            rows = []
            while i < n and _is_table_row(lines[i]):
                rows.append(_split_row(lines[i]))
                i += 1
            flow.append(_build_table(header, rows, st))
            continue

        if _ULI.match(line) or _OLI.match(line):
            flush_para()
            items, ordered = [], bool(_OLI.match(line))
            while i < n:
                mu, mo = _ULI.match(lines[i]), _OLI.match(lines[i])
                if mo:
                    items.append(mo.group(3))
                elif mu:
                    items.append(mu.group(2))
                elif lines[i].strip() == "":
                    break
                else:
                    break
                i += 1
            li = [ListItem(Paragraph(_inline(it, qmap), st["li"]), leftIndent=18)
                  for it in items]
            flow.append(ListFlowable(
                li, bulletType="1" if ordered else "bullet",
                bulletColor=colors.HexColor("#6b7280"), leftIndent=16,
                bulletFontName=CJK_FONT))
            continue

        para.append(line)
        i += 1

    flush_para()
    return flow


def _build_table(header: list[str], rows: list[list[str]], st: dict) -> Table:
    ncol = max([len(header)] + [len(r) for r in rows]) if rows else len(header)

    def _row(cells: list[str]) -> list:
        cells = cells + [""] * (ncol - len(cells))
        return [Paragraph(_inline(c, {}), st["cell"]) for c in cells]
    data = [_row(header)] + [_row(r) for r in rows]
    tbl = Table(data, hAlign="LEFT")
    tbl.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4f6")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return tbl


# ----------------------------------------------------------------- 文档组装

def render_lesson_pdf(plan: dict, knowledge_points: list[dict] | None = None,
                      questions: list[dict] | None = None) -> bytes:
    """把教案(及其引用的知识点/题目)渲染成 PDF 字节流。"""
    _ensure_font()
    st = _styles()
    knowledge_points = knowledge_points or []
    questions = questions or []
    qmap = {q["id"]: q.get("exercise_no") or q["id"] for q in questions}

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, topMargin=18 * mm, bottomMargin=18 * mm,
        leftMargin=18 * mm, rightMargin=18 * mm,
        title=plan.get("title") or "教案", author=plan.get("author") or "")

    flow: list = [Paragraph(html.escape(plan.get("title") or "未命名教案"), st["title"])]
    meta_line = " · ".join(
        html.escape(str(x)) for x in (
            plan.get("subject_name"), plan.get("textbook_title"), plan.get("chapter_title"),
            plan.get("grade"), plan.get("author"),
            f"v{plan.get('version')}" if plan.get("version") else None,
        ) if x)
    if meta_line:
        flow.append(Paragraph(meta_line, st["meta"]))
    flow.append(HRFlowable(width="100%", thickness=0.8, spaceAfter=10,
                           color=colors.HexColor("#9ca3af")))

    flow += _markdown_flowables(plan.get("raw_content") or "", st, qmap)

    if knowledge_points:
        flow.append(Spacer(1, 8))
        flow.append(HRFlowable(width="100%", thickness=0.6, spaceAfter=6,
                               color=colors.HexColor("#d1d5db")))
        flow.append(Paragraph("附录 · 知识点解释", st["h1"]))
        for kp in knowledge_points:
            flow.append(Paragraph(html.escape(kp.get("name") or ""), st["h3"]))
            content = (kp.get("content") or "").strip()
            if content:
                flow += _markdown_flowables(content, st, qmap)
            else:
                flow.append(Paragraph("（暂无讲解内容）", st["body"]))

    if questions:
        flow.append(Spacer(1, 8))
        flow.append(HRFlowable(width="100%", thickness=0.6, spaceAfter=6,
                               color=colors.HexColor("#d1d5db")))
        flow.append(Paragraph("附录 · 引用题目", st["h1"]))
        for q in questions:
            head = q.get("exercise_no") or q.get("id") or "题目"
            if q.get("page_no"):
                head = f"{head} · P{q['page_no']}"
            flow.append(Paragraph(html.escape(head), st["h3"]))
            flow += _markdown_flowables(q.get("question") or "", st, qmap)
            sol = q.get("solution")
            if sol:
                flow.append(Paragraph("参考解答", st["h4"]))
                flow += _markdown_flowables(sol, st, qmap)

    doc.build(flow)
    return buf.getvalue()
