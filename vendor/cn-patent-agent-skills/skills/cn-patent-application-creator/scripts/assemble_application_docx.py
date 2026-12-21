#!/usr/bin/env python3
"""按 Word 模板组装中国发明专利申请文件，并生成原生 Word 公式。

输入目录约定包含：权利要求书.md、说明书.md、说明书摘要.md、说明书附图.md
以及说明书附图目录。输出沿用模板的样式、分节、页眉、页脚、行号和页码设置。

公式编译逻辑位于同目录 ``docx_omml_math.py``；四文书 Markdown 解析与结构校验位于
同目录 ``docx_markdown_parser.py``。本模块负责 Word 模板装配、审阅批注、校验与按需导出，
并保留原有公开符号导入兼容性。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import suppress
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any
from zipfile import ZipFile

try:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt
except ImportError as exc:  # pragma: no cover - 环境错误路径
    raise SystemExit("缺少 python-docx；请在执行环境中安装 python-docx 后重试。") from exc

try:
    from lxml import etree
except ImportError as exc:  # pragma: no cover - 项目依赖缺失路径
    raise SystemExit("缺少 lxml；请先安装项目依赖。") from exc

try:
    from PIL import Image
except ImportError as exc:  # pragma: no cover - 项目依赖缺失路径
    raise SystemExit("缺少 Pillow；请先安装项目依赖。") from exc

_THIS_DIR = Path(__file__).resolve().parent
_REPO_SCRIPTS = _THIS_DIR.parents[2] / "scripts"
for _extra in (str(_THIS_DIR), str(_REPO_SCRIPTS)):
    if _extra not in sys.path:
        sys.path.insert(0, _extra)

from cn_patent_common.io_utils import FEATURE_CODE_RE, sha256_file as file_sha256  # noqa: E402
from docx_markdown_parser import (  # noqa: E402,F401
    CLAIM_STEP_RE,
    FIGURE_CITATION_RE,
    FIGURE_DESCRIPTION_RE,
    PENDING_BLOCK_RE,
    PENDING_MARK_RE,
    SPEC_PARAGRAPH_NUMBER_RE,
    FigureSpec,
    SpecItem,
    classify_spec_block as _classify_spec_block,
    markdown_blocks,
    parse_abstract,
    parse_claims,
    parse_figures,
    parse_specification as _parse_specification,
    read_text,
    resolve_figure_path,
    split_claim_paragraphs,
    validate_specification_structure,
)
from docx_omml_math import (  # noqa: E402,F401
    CJK_RE,
    DISPLAY_FORMULA_RE,
    FORMULA_TOKEN_RE,
    IDENTIFIER_RE,
    INLINE_EQUATION_RE,
    INLINE_EXPLICIT_RE,
    LATEX_LITERAL_ESCAPES,
    LATEX_MACRO_RE,
    LATEX_OPERATOR_NAME_MACROS,
    LATEX_RESIDUAL_RE,
    LATEX_SYMBOL_MACROS,
    FormulaNode,
    FormulaParser,
    MathRegistry,
    MathSpec,
    _math_container,
    _math_element,
    _math_run,
    _replace_latex_macro,
    append_omath,
    build_omath,
    collect_math_symbols,
    extract_function_calls,
    looks_like_display_formula,
    normalize_formula,
    render_formula_node,
    tokenize_inline_math,
)

EXPECTED_HEADERS = ["权利要求书", "说明书", "说明书附图", "说明书摘要", "摘要附图"]
REQUIRED_PARAGRAPH_STYLES = ["Normal (Web)", "Title", "Heading 1", "正文2", "附图图号"]
REQUIRED_CHARACTER_STYLE = "Strong"  # 中文 Word 界面显示为“要点”
REPORT_SCHEMA = "cn-patent-docx-assembly/v2"
PROJECT_TEMPLATE_NAME = "模版.docx"
DEFAULT_COMMENT_AUTHOR = "Mr.Smith"
REPO_ROOT = Path(__file__).resolve().parents[3]


def classify_spec_block(value: str) -> SpecItem:
    return _classify_spec_block(
        value,
        normalize_fn=normalize_formula,
        looks_like_fn=looks_like_display_formula,
    )


def parse_specification(path: Path) -> list[SpecItem]:
    return _parse_specification(
        path,
        normalize_fn=normalize_formula,
        looks_like_fn=looks_like_display_formula,
    )


# 生产与独立验证共用编号约束，但分别读取各自当前的 DOCX 字节。
_numbering_spec = importlib.util.spec_from_file_location(
    "cn_docx_numbering_contract", Path(__file__).with_name("verify_docx_assembly.py")
)
if _numbering_spec is None or _numbering_spec.loader is None:
    raise RuntimeError("无法加载 DOCX 编号约束")
_numbering = importlib.util.module_from_spec(_numbering_spec)
_numbering_spec.loader.exec_module(_numbering)


def _parse_numbering_bytes(
    numbering_bytes: bytes, styles_bytes: bytes | None = None,
) -> dict[int, set[int]]:
    return _numbering._parse_final_numbering(numbering_bytes, styles_bytes)


def parse_template_numbering(template_path: Path) -> dict[int, set[int]] | None:
    """缺少编号部件返回 None；损坏或非法编号定义明确失败。"""
    with ZipFile(template_path) as archive:
        names = set(archive.namelist())
        if "word/numbering.xml" not in names:
            return None
        styles_bytes = archive.read("word/styles.xml") if "word/styles.xml" in names else None
        try:
            return _parse_numbering_bytes(archive.read("word/numbering.xml"), styles_bytes)
        except (_numbering.ET.ParseError, ValueError) as exc:
            raise ValueError(f"模板 numbering.xml 无效：{exc}") from exc


def project_application_template() -> Path:
    """仓库根目录的最终专利申请文件模板。"""
    return REPO_ROOT / PROJECT_TEMPLATE_NAME


def resolve_application_template(explicit: Path | None) -> Path:
    """默认使用项目模板。案件目录中的 ``输出模版.docx`` 不参与选择。"""
    if explicit is not None:
        return explicit.expanduser().resolve()
    template = project_application_template()
    if not template.is_file():
        raise FileNotFoundError(
            f"未找到项目专利申请模板：{template}。"
            "不要改用案件目录中的输出模版.docx；如需替换，请显式传入 --template。"
        )
    return template.resolve()


def select_step_ilvl(available_levels: set[int]) -> int:
    """为步骤段落选择模板已定义的层级：优先 ``>0`` 的最小层级，否则退回 ``0``。

    单级模板只定义 ``ilvl=0`` 时，步骤段落也使用 ``ilvl=0``（避免引用未定义层级）。
    项目模板若在正文中示范了另一个步骤层级，由 ``template_step_ilvl`` 优先采用示范值。
    """

    if not available_levels:
        raise ValueError("模板未提供任何 numId/ilvl 定义，无法生成步骤段落")
    ordered = sorted(available_levels)
    for level in ordered:
        if level > 0:
            return level
    return ordered[0]


def template_step_ilvl(doc: Document, claim_num_id: int, available_levels: set[int]) -> int:
    """模板正文已经示范步骤层级时采用该层级，否则退回最小可用子层。"""
    observed: list[int] = []
    for paragraph in doc.paragraphs:
        ppr = paragraph._p.pPr
        if ppr is None or ppr.numPr is None:
            continue
        numid = ppr.numPr.find(qn("w:numId"))
        if numid is None or numid.get(qn("w:val")) != str(claim_num_id):
            continue
        ilvl = ppr.numPr.find(qn("w:ilvl"))
        raw = "0" if ilvl is None or ilvl.get(qn("w:val")) is None else ilvl.get(qn("w:val"))
        if not raw.isdigit():
            continue
        level = int(raw)
        if level > 0 and level in available_levels and level not in observed:
            observed.append(level)
    if len(observed) > 1:
        raise ValueError(
            f"模板权利要求 numId={claim_num_id} 示范了多个步骤层级 {observed}，无法确定应使用哪一层"
        )
    if len(observed) == 1:
        return observed[0]
    return select_step_ilvl(available_levels)


def claim_step_properties(claim_ppr, available_levels: set[int], step_ilvl: int | None = None):
    """复制模板权利要求属性，并把 ilvl 切到模板已定义的步骤层级。"""

    result = deepcopy(claim_ppr)
    numpr = result.find(qn("w:numPr"))
    if numpr is None:
        raise ValueError("模板权利要求缺少 numPr，无法生成步骤段落")
    numid = numpr.find(qn("w:numId"))
    if numid is None or numid.get(qn("w:val")) is None:
        raise ValueError("模板权利要求 numPr 缺少 numId，无法生成步骤段落")
    level = select_step_ilvl(available_levels) if step_ilvl is None else step_ilvl
    if level not in available_levels:
        raise ValueError(f"步骤层级 ilvl={level} 不在模板编号定义中")
    ilvl = numpr.find(qn("w:ilvl"))
    if ilvl is None:
        ilvl = OxmlElement("w:ilvl")
        numpr.insert(0, ilvl)
    ilvl.set(qn("w:val"), str(level))
    ind = result.find(qn("w:ind"))
    if ind is not None:
        result.remove(ind)
    return result


def validate_numbering_references(
    document_xml: bytes, numbering: dict[int, set[int]] | None,
) -> None:
    """根据最终 DOCX 的真实定义检查显式编号引用，而非旧模板映射。"""
    _numbering._validate_numbering_references(document_xml, numbering)




def validate_template(doc: Document) -> list:
    if len(doc.sections) != 5:
        raise ValueError(f"输出模板必须包含5个分节，实际为 {len(doc.sections)}")
    missing = [name for name in REQUIRED_PARAGRAPH_STYLES if name not in doc.styles]
    if missing:
        raise ValueError(f"输出模板缺少段落样式：{missing}")
    if REQUIRED_CHARACTER_STYLE not in doc.styles:
        raise ValueError("输出模板缺少“要点”字符样式（OOXML/英文名 Strong）")
    headers = [
        section.header.paragraphs[0].text.strip() if section.header.paragraphs else ""
        for section in doc.sections
    ]
    if headers != EXPECTED_HEADERS:
        raise ValueError(f"输出模板页眉顺序错误：{headers}")
    first = doc.paragraphs[0]._p.pPr if doc.paragraphs else None
    if first is None or first.numPr is None:
        raise ValueError("输出模板首段必须提供权利要求自动编号格式")
    return [deepcopy(section._sectPr) for section in doc.sections]


def clear_body_keep_final_sectpr(doc: Document, final_sectpr) -> None:
    body = doc._body._element
    for child in list(body):
        body.remove(child)
    body.append(deepcopy(final_sectpr))


def copy_paragraph_properties(paragraph, source_ppr) -> None:
    existing = paragraph._p.pPr
    if existing is not None:
        paragraph._p.remove(existing)
    paragraph._p.insert(0, deepcopy(source_ppr))


def copy_run_properties(run, source_rpr) -> None:
    if source_rpr is None:
        return
    existing = run._r.rPr
    if existing is not None:
        run._r.remove(existing)
    run._r.insert(0, deepcopy(source_rpr))


def set_east_asia_font(run, font_name: str) -> None:
    run.font.name = font_name
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.rFonts
    if rfonts is None:
        rfonts = rpr._add_rFonts()
    rfonts.set(qn("w:eastAsia"), font_name)
    rfonts.set(qn("w:ascii"), font_name)
    rfonts.set(qn("w:hAnsi"), font_name)


def end_section(paragraph, sectpr) -> None:
    ppr = paragraph._p.get_or_add_pPr()
    existing = ppr.sectPr
    if existing is not None:
        ppr.remove(existing)
    ppr.append(deepcopy(sectpr))


def apply_highlight(run) -> None:
    rPr = run._r.get_or_add_rPr()
    hl = OxmlElement("w:highlight")
    hl.set(qn("w:val"), "yellow")
    rPr.append(hl)


CLAIM_LOCATOR_RE = re.compile(r"(?:权利要求|claim[-_ ]?)(\d+)", re.IGNORECASE)


def _required_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"待决项缺少{label}，不能只插入编号")
    text = value.strip()
    if "【" in text or "】" in text:
        raise ValueError(f"待决项的{label}不能再嵌套待决标记")
    if FEATURE_CODE_RE.search(text):
        raise ValueError(f"待决内容不得包含区别特征代码（如 F001），请改为区别特征名称：{text}")
    return text


def load_review_injections(path: Path | None) -> list[dict[str, Any]]:
    """读取可在审稿版独立决定的待决项。源稿本身不写这些内容。"""

    if path is None:
        return []
    if not path.is_file():
        raise FileNotFoundError(f"待决清单不存在：{path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    decisions = payload.get("decisions") if isinstance(payload, dict) else None
    if not isinstance(decisions, list):
        raise ValueError("待决清单的 decisions 必须是数组")
    injections: list[dict[str, Any]] = []
    for decision in decisions:
        if not isinstance(decision, dict):
            continue
        target = decision.get("target") if isinstance(decision.get("target"), dict) else {}
        kind = target.get("kind")
        locator = target.get("locator")
        decision_id = decision.get("id")
        if kind not in {"claim", "specification", "abstract", "process", "ledger", "drawing", "review", "application"}:
            continue
        if not isinstance(decision_id, str) or not re.fullmatch(r"D\d{3}", decision_id):
            raise ValueError("待决项编号必须是 D 加三位数字，但正文不能只写这个编号")
        if not isinstance(locator, str) or not locator.strip():
            raise ValueError(f"{decision_id} 缺少位置")
        locator = _required_text(locator, "位置")
        options = decision.get("options")
        if not isinstance(options, list) or not options:
            raise ValueError(f"{decision_id} 没有备选，审稿人无法在正文里直接决定")
        clean_options = [_required_text(item, "备选") for item in options]
        injections.append({
            "id": decision_id,
            "kind": kind,
            "locator": locator,
            "question": _required_text(decision.get("question"), "问题"),
            "adopted_default": _required_text(decision.get("adopted_default"), "当前稿做法"),
            "options": clean_options,
        })
    return injections


def render_pending_note(item: dict[str, Any]) -> str:
    """写成不看其他文件也能选择的 Word 批注正文。编号与特征代码均不出现。"""

    question = item["question"]
    if question[-1:] not in "。？！":
        question += "。"
    options = "；".join(item["options"])
    return (
        f"位置：{item['locator']}。{question}"
        f"当前稿已经按「{item['adopted_default']}」处理。"
        f"请直接选择：{options}。"
    )


def plan_review_notes(
    claims: list[str],
    specification: list[SpecItem],
    injections: list[dict[str, Any]],
    copy_kind: str,
) -> dict[str, Any]:
    """审稿版把完整问题放到对应正文旁边；提交版不插入。"""

    notes: dict[str, Any] = {"lead": [], "claims": {}, "specification": {}, "abstract": []}
    if copy_kind != "review" or not injections:
        return notes
    def title_index() -> int:
        return next((i for i, spec in enumerate(specification) if spec.kind == "title"), 0)

    def claim_index(value: str) -> int | None:
        match = CLAIM_LOCATOR_RE.search(value)
        if match is None or not claims:
            return None
        index = int(match.group(1)) - 1
        return index if 0 <= index < len(claims) else 0

    for item in sorted(injections, key=lambda value: value["id"]):
        note = {**item, "text": render_pending_note(item)}
        locator = item["locator"]
        if item["kind"] == "abstract":
            notes["abstract"].append(note)
        elif item["kind"] == "claim":
            notes["claims"].setdefault(0 if claim_index(locator) is None else claim_index(locator), []).append(note)
        elif item["kind"] == "application" and claim_index(locator) is not None:
            notes["claims"].setdefault(claim_index(locator), []).append(note)
        elif locator in {"发明名称", "title", "说明书标题"}:
            notes["specification"].setdefault(title_index(), []).append(note)
        elif item["kind"] == "specification":
            hits = [i for i, spec in enumerate(specification) if locator in spec.text]
            notes["specification"].setdefault(hits[0] if len(hits) == 1 else title_index(), []).append(note)
        elif claim_index(item["question"]) is not None and item["kind"] in {"application", "ledger", "review", "process", "drawing"}:
            notes["claims"].setdefault(claim_index(item["question"]), []).append(note)
        else:
            notes["lead"].append(note)
    return notes


def add_pending_note(doc: Document, text: str):
    """待决说明使用正文样式，不进入权利要求自动编号。"""

    paragraph = doc.add_paragraph(style="正文2")
    paragraph.paragraph_format.first_line_indent = Pt(0)
    run = paragraph.add_run(text)
    set_east_asia_font(run, "宋体")
    run.font.size = Pt(12)
    apply_highlight(run)
    ppr = paragraph._p.get_or_add_pPr()
    numbering = ppr.find(qn("w:numPr"))
    if numbering is not None:
        ppr.remove(numbering)
    # numId=0 取消样式继承的编号，避免待决段占用权利要求编号。
    numpr = OxmlElement("w:numPr")
    ilvl = OxmlElement("w:ilvl")
    ilvl.set(qn("w:val"), "0")
    numid = OxmlElement("w:numId")
    numid.set(qn("w:val"), "0")
    numpr.extend((ilvl, numid))
    ppr.append(numpr)
    return paragraph


def attach_pending_comment(doc: Document, paragraph, text: str, author: str = DEFAULT_COMMENT_AUTHOR) -> None:
    """将待决事项写入标准 Word 审阅批注，不改变正文排版与分页。"""

    runs = [run for run in paragraph.runs if run.text]
    if not runs:
        runs = list(paragraph.runs)
    if not runs:
        runs = [paragraph.add_run(" ")]
    doc.add_comment(runs=runs, text=text, author=author, initials="")


def remember_pending_note(
    pending_marks: list,
    note: dict[str, Any],
    *,
    author: str = DEFAULT_COMMENT_AUTHOR,
    delivery_mode: str = "word_comment",
) -> None:
    pending_marks.append({
        "id": note["id"],
        "location": note["locator"],
        "question": note["question"],
        "adopted_default": note["adopted_default"],
        "options": list(note["options"]),
        "author": author,
        "delivery_mode": delivery_mode,
    })


def strip_pending_text(text: str) -> str:
    text = PENDING_BLOCK_RE.sub("", text)
    text = PENDING_MARK_RE.sub("", text)
    return text.strip()


def process_pending_marks(text: str, copy_kind: str, location: str, pending_marks: list) -> tuple[str, bool]:
    legacy = PENDING_MARK_RE.findall(text)
    has_block = PENDING_BLOCK_RE.search(text) is not None
    if copy_kind == "submission":
        text = PENDING_BLOCK_RE.sub("", text)
        text = PENDING_MARK_RE.sub("", text)
        if "【待决" in text or "【/待决】" in text:
            raise ValueError("提交副本存在残缺待决标记")
        return text, False
    if not legacy and not has_block:
        return text, False
    for mark in legacy:
        pending_marks.append({"id": f"D{mark}", "location": location})
    return text, True


def add_claim(
    doc: Document,
    text: str,
    claim_ppr,
    claim_rpr,
    registry: MathRegistry,
    symbols: tuple[str, ...],
    highlight: bool = False,
):
    paragraph = doc.add_paragraph()
    copy_paragraph_properties(paragraph, claim_ppr)
    for is_math, value in tokenize_inline_math(text, symbols):
        if is_math:
            append_omath(paragraph, registry, value)
        elif value:
            run = paragraph.add_run(value)
            copy_run_properties(run, claim_rpr)
            if highlight:
                apply_highlight(run)
    return paragraph


def add_plain_run(paragraph, text: str, highlight: bool = False, *, size_pt: float = 12, bold: bool = False) -> None:
    if not text:
        return
    run = paragraph.add_run(text)
    set_east_asia_font(run, "宋体")
    run.font.size = Pt(size_pt)
    if bold:
        run.bold = True
    if highlight:
        apply_highlight(run)


def _apply_table_borders(table) -> None:
    tbl_pr = table._tbl.tblPr
    existing = tbl_pr.find(qn("w:tblBorders"))
    if existing is not None:
        tbl_pr.remove(existing)
    borders = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        edge = OxmlElement(f"w:{side}")
        edge.set(qn("w:val"), "single")
        edge.set(qn("w:sz"), "4")
        edge.set(qn("w:space"), "0")
        edge.set(qn("w:color"), "000000")
        borders.append(edge)
    tbl_pr.append(borders)


def add_spec_table(
    doc: Document,
    item: SpecItem,
    registry: MathRegistry,
    symbols: tuple[str, ...],
    copy_kind: str = "review",
    location: str = "说明书表格",
    pending_marks: list | None = None,
):
    rows = item.rows
    if not rows:
        raise ValueError("说明书表格缺少数据行")
    col_count = max(len(row) for row in rows)
    table = doc.add_table(rows=len(rows), cols=col_count)
    table.alignment = WD_ALIGN_PARAGRAPH.CENTER
    table.autofit = True
    _apply_table_borders(table)
    marks = pending_marks if pending_marks is not None else []
    for row_index, row_cells in enumerate(rows):
        is_header = row_index == 0
        for col_index in range(col_count):
            raw_cell = row_cells[col_index] if col_index < len(row_cells) else ""
            cell_text, highlight = process_pending_marks(raw_cell, copy_kind, location, marks)
            paragraph = table.cell(row_index, col_index).paragraphs[0]
            paragraph.paragraph_format.first_line_indent = Pt(0)
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER if is_header else WD_ALIGN_PARAGRAPH.LEFT
            for is_math, value in tokenize_inline_math(cell_text, symbols):
                if is_math:
                    append_omath(paragraph, registry, value)
                else:
                    add_plain_run(paragraph, value, highlight, size_pt=10.5, bold=is_header)
    return table


def add_spec_item(
    doc: Document,
    item: SpecItem,
    registry: MathRegistry,
    symbols: tuple[str, ...],
    processed_text: str = None,
    highlight: bool = False,
):
    text = processed_text if processed_text is not None else item.text
    if item.kind == "title":
        paragraph = doc.add_paragraph(style="Title")
        run = paragraph.add_run(text)
        if highlight: apply_highlight(run)
        return paragraph
    if item.kind == "heading":
        paragraph = doc.add_paragraph(style="Heading 1")
        run = paragraph.add_run(text)
        run.style = doc.styles[REQUIRED_CHARACTER_STYLE]
        if highlight: apply_highlight(run)
        return paragraph
    if item.kind == "formula":
        paragraph = doc.add_paragraph(style="正文2")
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.first_line_indent = Pt(0)
        append_omath(paragraph, registry, text)
        punctuation = paragraph.add_run("。")
        set_east_asia_font(punctuation, "宋体")
        punctuation.font.size = Pt(12)
        return paragraph

    paragraph = doc.add_paragraph(style="正文2")
    for is_math, value in tokenize_inline_math(text, symbols):
        if is_math:
            append_omath(paragraph, registry, value)
        else:
            add_plain_run(paragraph, value, highlight)
    return paragraph


def image_size(path: Path, max_width_in: float, max_height_in: float) -> tuple[float, float]:
    with Image.open(path) as image:
        width_px, height_px = image.size
    scale = min(max_width_in / width_px, max_height_in / height_px)
    return width_px * scale, height_px * scale


def add_figure(doc: Document, figure: FigureSpec, page_break_before: bool):
    width, height = image_size(figure.path, max_width_in=6.25, max_height_in=8.75)
    image_p = doc.add_paragraph(style="附图图号")
    image_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    image_p.paragraph_format.space_before = Pt(0)
    image_p.paragraph_format.space_after = Pt(0)
    image_p.paragraph_format.keep_with_next = True
    image_p.paragraph_format.page_break_before = page_break_before
    image_p.add_run().add_picture(str(figure.path), width=Inches(width), height=Inches(height))

    caption_p = doc.add_paragraph(style="附图图号")
    caption_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    caption_p.paragraph_format.space_before = Pt(0)
    caption_p.paragraph_format.space_after = Pt(0)
    caption_p.paragraph_format.keep_together = True
    caption_run = caption_p.add_run(f"图{figure.number}")
    set_east_asia_font(caption_run, "宋体")
    caption_run.font.size = Pt(12)
    return caption_p


def add_abstract_figure(doc: Document, figure: FigureSpec):
    width, height = image_size(figure.path, max_width_in=6.10, max_height_in=8.85)
    paragraph = doc.add_paragraph(style="附图图号")
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.space_before = Pt(0)
    paragraph.paragraph_format.space_after = Pt(0)
    paragraph.add_run().add_picture(str(figure.path), width=Inches(width), height=Inches(height))
    return paragraph


def require_word_automation():
    if sys.platform != "win32":
        raise RuntimeError("Microsoft Word 自动化仅在 Windows 可用")
    try:
        import win32com.client as win32
    except ImportError as exc:
        raise RuntimeError("缺少 pywin32，无法调用 Microsoft Word") from exc
    return win32


def export_pdf_with_libreoffice(path: Path, pdf_path: Path) -> None:
    executable = shutil.which("libreoffice") or shutil.which("soffice")
    if executable is None:
        raise RuntimeError("未找到 LibreOffice，无法在非 Windows 环境导出视觉检查 PDF")
    with tempfile.TemporaryDirectory(prefix="cn_patent_lo_export_") as temporary:
        out_dir = Path(temporary)
        completed = subprocess.run(
            [
                executable,
                "--headless",
                "--convert-to",
                "pdf:writer_pdf_Export",
                "--outdir",
                str(out_dir),
                str(path.resolve()),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
        )
        generated = out_dir / f"{path.stem}.pdf"
        if completed.returncode != 0 or not generated.is_file():
            detail = (completed.stderr or completed.stdout).strip()
            raise RuntimeError(f"LibreOffice 导出 PDF 失败：{detail}")
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(generated, pdf_path)


def count_pdf_pages(pdf_path: Path) -> int:
    executable = shutil.which("pdfinfo")
    if executable is None:
        raise RuntimeError("未找到 pdfinfo，无法核对视觉检查页数")
    completed = subprocess.run(
        [executable, str(pdf_path)],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    match = re.search(r"^Pages:\s*(\d+)\s*$", completed.stdout, flags=re.MULTILINE)
    if match is None:
        raise RuntimeError("pdfinfo 输出中未找到页数")
    return int(match.group(1))


def process_with_word(path: Path, registry: MathRegistry, pdf_path: Path | None) -> int | None:
    """刷新文档并按需导出 PDF；公式已在保存前直接写成 OMML。"""

    if pdf_path is None:
        return None
    if sys.platform != "win32":
        export_pdf_with_libreoffice(path, pdf_path)
        return count_pdf_pages(pdf_path)

    win32 = require_word_automation()
    word = win32.DispatchEx("Word.Application")
    word.Visible = False
    word.DisplayAlerts = 0
    document = None
    try:
        document = word.Documents.Open(str(path.resolve()), False, False)
        for story in document.StoryRanges:
            with suppress(Exception):
                story.Fields.Update()
        document.Repaginate()
        page_count = int(document.ComputeStatistics(2))
        document.Save()
        if pdf_path is not None:
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            document.ExportAsFixedFormat(str(pdf_path.resolve()), 17)
        document.Close(False)
        document = None
        return page_count
    finally:
        if document is not None:
            document.Close(False)
        word.Quit()


def render_pdf_to_png(pdf_path: Path, render_dir: Path) -> list[Path]:
    executable = shutil.which("pdftoppm")
    if executable is None:
        raise RuntimeError("未找到 pdftoppm，无法把 Word 导出的 PDF 渲染为逐页 PNG")
    # Windows 版 Poppler 对包含中文的路径兼容性不稳定。使用系统临时目录中的
    # ASCII 文件名完成栅格化，再复制回案件工作区，避免路径编码导致假失败。
    with tempfile.TemporaryDirectory(prefix="cn_patent_docx_render_") as staging_raw:
        staging = Path(staging_raw)
        staged_pdf = staging / "input.pdf"
        shutil.copy2(pdf_path, staged_pdf)
        prefix = staging / "page"
        subprocess.run(
            [executable, "-png", "-r", "120", str(staged_pdf), str(prefix)],
            check=True,
        )
        staged_pages = sorted(staging.glob("page-*.png"))
        if not staged_pages:
            raise RuntimeError("pdftoppm 未生成逐页 PNG")
        pages: list[Path] = []
        for source in staged_pages:
            target = render_dir / source.name
            shutil.copy2(source, target)
            pages.append(target)
        return pages


def inspect_package(
    path: Path,
    expected_math_count: int,
    heading_style_id: str,
    strong_style_id: str,
    template_numbering: dict[int, set[int]] | None = None,
) -> dict:
    with ZipFile(path) as archive:
        names = set(archive.namelist())
        document_bytes = archive.read("word/document.xml")
        numbering_bytes = archive.read("word/numbering.xml") if "word/numbering.xml" in names else None
        styles_bytes = archive.read("word/styles.xml") if "word/styles.xml" in names else None
        root = etree.fromstring(document_bytes)
    final_numbering = (
        None if numbering_bytes is None else _parse_numbering_bytes(numbering_bytes, styles_bytes)
    )
    namespaces = {
        "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
        "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    }
    math_count = len(root.xpath(".//m:oMath", namespaces=namespaces))
    strong_count = len(
        root.xpath(
            './/w:p[w:pPr/w:pStyle[@w:val=$heading]]/w:r/w:rPr/w:rStyle[@w:val=$strong]',
            namespaces=namespaces,
            heading=heading_style_id,
            strong=strong_style_id,
        )
    )
    markers = root.xpath('.//w:t[contains(text(), "[[EQ")]/text()', namespaces=namespaces)
    if markers:
        raise RuntimeError(f"仍有公式占位符未转换：{markers}")
    if math_count != expected_math_count:
        raise RuntimeError(f"公式对象数量错误：期望 {expected_math_count}，实际 {math_count}")
    # 这里必须消费最终 DOCX 内的编号定义，而不是组装前模板的旧映射。
    validate_numbering_references(document_bytes, final_numbering)
    return {"math_count": math_count, "strong_heading_run_count": strong_count}


def build_document(
    source_dir: Path,
    template_path: Path,
    output_path: Path,
    render_dir: Path | None,
    copy_kind: str = "review",
    pending_decisions_path: Path | None = None,
    comment_author: str = DEFAULT_COMMENT_AUTHOR,
) -> dict:
    claims_path = source_dir / "权利要求书.md"
    spec_path = source_dir / "说明书.md"
    abstract_path = source_dir / "说明书摘要.md"
    figure_index_path = source_dir / "说明书附图.md"
    for path in [template_path, claims_path, spec_path, abstract_path, figure_index_path]:
        if not path.is_file():
            raise FileNotFoundError(path)

    claims = parse_claims(claims_path)
    specification = parse_specification(spec_path)
    abstract, abstract_figure_number = parse_abstract(abstract_path)
    review_notes = plan_review_notes(
        claims,
        specification,
        load_review_injections(pending_decisions_path),
        copy_kind,
    )
    figures = parse_figures(figure_index_path)
    validate_specification_structure(specification, figures)
    by_number = {figure.number: figure for figure in figures}
    if abstract_figure_number not in by_number:
        raise ValueError(f"摘要附图图号不存在：图{abstract_figure_number}")
    symbols = collect_math_symbols(specification)
    registry = MathRegistry()

    pending_marks = []
    doc = Document(template_path)
    section_props = validate_template(doc)
    heading_style_id = doc.styles["Heading 1"].style_id
    strong_style_id = doc.styles[REQUIRED_CHARACTER_STYLE].style_id
    claim_ppr = deepcopy(doc.paragraphs[0]._p.pPr)
    claim_rpr = next(
        (deepcopy(run._r.rPr) for run in doc.paragraphs[0].runs if run.text),
        None,
    )
    template_numbering = parse_template_numbering(template_path)
    claim_numpr = claim_ppr.find(qn("w:numPr"))
    claim_numid_elem = claim_numpr.find(qn("w:numId")) if claim_numpr is not None else None
    claim_num_id_value: int | None = None
    if claim_numid_elem is not None and claim_numid_elem.get(qn("w:val")) is not None:
        try:
            claim_num_id_value = int(claim_numid_elem.get(qn("w:val")))
        except ValueError:
            claim_num_id_value = None
    if claim_num_id_value not in (None, 0):
        if template_numbering is None:
            raise ValueError("模板缺少或损坏 word/numbering.xml，但权利要求模板存在编号引用")
        available_levels = template_numbering.get(claim_num_id_value, set())
        if not available_levels:
            raise ValueError(
                f"权利要求模板引用了未定义或无真实层级的 numId={claim_num_id_value}"
            )
        step_ilvl = template_step_ilvl(doc, claim_num_id_value, available_levels)
    else:
        # numId=0 是取消编号；不为取消编号的段落伪造编号实例。
        available_levels = {0}
        step_ilvl = 0
    clear_body_keep_final_sectpr(doc, section_props[-1])

    last = None
    step_ppr = claim_step_properties(claim_ppr, available_levels, step_ilvl)
    first_claim_p = None
    claim_idx = 1
    for claim_index, claim in enumerate(claims):
        parts = split_claim_paragraphs(claim)
        loc = f"权利要求{claim_idx}"
        claim_idx += 1
        claim_anchor_p = None
        for index, part in enumerate(parts):
            processed_text, highlight = process_pending_marks(part, copy_kind, loc, pending_marks)
            last = add_claim(
                doc,
                processed_text,
                claim_ppr if index == 0 else step_ppr,
                claim_rpr,
                registry,
                symbols,
                highlight,
            )
            if claim_anchor_p is None:
                claim_anchor_p = last
            if first_claim_p is None:
                first_claim_p = last
        for note in review_notes["claims"].get(claim_index, []):
            attach_pending_comment(doc, claim_anchor_p, note["text"], comment_author)
            remember_pending_note(pending_marks, note, author=comment_author)
    if first_claim_p is not None:
        for note in review_notes["lead"]:
            attach_pending_comment(doc, first_claim_p, note["text"], comment_author)
            remember_pending_note(pending_marks, note, author=comment_author)
    if last is None:
        raise ValueError("权利要求为空")
    end_section(last, section_props[0])

    table_count = 0
    last_is_table = False
    for spec_index, item in enumerate(specification):
        loc = f"说明书:{item.text[:20]}"
        if item.kind == "table":
            table = add_spec_table(
                doc, item, registry, symbols,
                copy_kind=copy_kind, location=loc, pending_marks=pending_marks,
            )
            table_count += 1
            last_is_table = True
            anchor_p = table.cell(0, 0).paragraphs[0]
            for note in review_notes["specification"].get(spec_index, []):
                attach_pending_comment(doc, anchor_p, note["text"], comment_author)
                remember_pending_note(pending_marks, note, author=comment_author)
            continue
        processed_text, highlight = process_pending_marks(item.text, copy_kind, loc, pending_marks)
        last = add_spec_item(doc, item, registry, symbols, processed_text, highlight)
        last_is_table = False
        for note in review_notes["specification"].get(spec_index, []):
            attach_pending_comment(doc, last, note["text"], comment_author)
            remember_pending_note(pending_marks, note, author=comment_author)
    if last_is_table:
        # 分节符必须挂在 body 级段落上，不能直接挂在表格后缺少段落的位置。
        last = doc.add_paragraph(style="正文2")
        last.paragraph_format.first_line_indent = Pt(0)
    end_section(last, section_props[1])

    for index, figure in enumerate(figures):
        last = add_figure(doc, figure, page_break_before=index > 0)
    end_section(last, section_props[2])

    abstract_text, highlight = process_pending_marks(abstract, copy_kind, "摘要", pending_marks)
    abstract_p = doc.add_paragraph(style="正文2")
    abstract_run = abstract_p.add_run(abstract_text)
    set_east_asia_font(abstract_run, "宋体")
    abstract_run.font.size = Pt(12)
    if highlight:
        apply_highlight(abstract_run)
    last_abstract = abstract_p
    for note in review_notes["abstract"]:
        attach_pending_comment(doc, abstract_p, note["text"], comment_author)
        remember_pending_note(pending_marks, note, author=comment_author)
    end_section(last_abstract, section_props[3])
    add_abstract_figure(doc, by_number[abstract_figure_number])

    output_path.parent.mkdir(parents=True, exist_ok=True)
    title = strip_pending_text(next(item.text for item in specification if item.kind == "title"))
    doc.core_properties.title = title
    doc.core_properties.subject = "中国发明专利申请文件"
    doc.save(output_path)

    pdf_path = None
    if render_dir is not None:
        render_dir.mkdir(parents=True, exist_ok=True)
        pdf_path = render_dir / f"{output_path.stem}.pdf"
    page_count = process_with_word(output_path, registry, pdf_path)
    package = inspect_package(
        output_path,
        len(registry.specs),
        heading_style_id,
        strong_style_id,
        template_numbering=template_numbering or None,
    )

    check = Document(output_path)
    headers = [
        section.header.paragraphs[0].text.strip() if section.header.paragraphs else ""
        for section in check.sections
    ]
    heading_texts = [p.text for p in check.paragraphs if p.style.name == "Heading 1"]
    if headers != EXPECTED_HEADERS:
        raise RuntimeError(f"输出页眉错误：{headers}")
    if package["strong_heading_run_count"] != len(heading_texts):
        raise RuntimeError(
            "说明书小标题未全部应用“要点”样式："
            f"标题 {len(heading_texts)}，要点样式 {package['strong_heading_run_count']}"
        )
    if len(check.inline_shapes) != len(figures) + 1:
        raise RuntimeError("说明书附图或摘要附图数量错误")

    rendered_pages: list[Path] = []
    if pdf_path is not None:
        rendered_pages = render_pdf_to_png(pdf_path, render_dir)
        if page_count is None or len(rendered_pages) != page_count:
            raise RuntimeError(
                f"PDF 页数与 PNG 页数不一致：PDF {page_count}，PNG {len(rendered_pages)}"
            )

    return {
        "schema": REPORT_SCHEMA,
        "status": (
            "STRUCTURE_VERIFIED_VISUAL_REVIEW_PENDING"
            if render_dir is not None
            else "STRUCTURE_VERIFIED"
        ),
        "output": str(output_path.resolve()),
        "output_sha256": file_sha256(output_path),
        "inputs": {
            "template": str(template_path.resolve()),
            "template_sha256": file_sha256(template_path),
            "source_dir": str(source_dir.resolve()),
            "artifacts": [
                {"artifact_id": "claims", "path": str(claims_path.resolve()), "sha256": file_sha256(claims_path)},
                {"artifact_id": "specification", "path": str(spec_path.resolve()), "sha256": file_sha256(spec_path)},
                {"artifact_id": "abstract", "path": str(abstract_path.resolve()), "sha256": file_sha256(abstract_path)},
                {"artifact_id": "figure_index", "path": str(figure_index_path.resolve()), "sha256": file_sha256(figure_index_path)},
            ] + [
                {"artifact_id": f"figure_{figure.number}", "path": str(figure.path.resolve()), "sha256": file_sha256(figure.path)}
                for figure in figures
            ] + (
                [{
                    "artifact_id": "pending_decisions",
                    "path": str(pending_decisions_path.resolve()),
                    "sha256": file_sha256(pending_decisions_path),
                }]
                if pending_decisions_path is not None else []
            ),
        },
        "evidence_scope": {
            "proves": [
                "DOCX ZIP/XML、分节、页眉、样式、原生公式对象和嵌入图片数量满足本脚本合同",
                "输出 DOCX 绑定当前模板、四文书源文件和每幅嵌入图片的 SHA-256",
            ],
            "does_not_prove": [
                "申请文件的法律实体条件已经满足",
                "未请求视觉检查时的逐页视觉效果",
                "附图本身不存在视觉缺陷",
            ],
        },
        "math_generation": {
            "engine": "direct_omml",
            "platform": sys.platform,
            "word_automation_required": False,
        },
        "counts": {
            "claims": len(claims),
            "specification_items": len(specification),
            "headings_with_strong_style": package["strong_heading_run_count"],
            "native_word_math_objects": package["math_count"],
            "figures": len(figures),
            "inline_images": len(check.inline_shapes),
            "sections": len(check.sections),
            "pages": page_count,
            "tables": table_count,
            "review_comments": len([
                item for item in pending_marks
                if isinstance(item, dict) and item.get("delivery_mode") == "word_comment"
            ]),
        },
        "headers": headers,
        "abstract_figure": abstract_figure_number,
        "copy_kind": copy_kind,
        "comment_author": comment_author,
        "pending_marks": pending_marks,
        "render": {
            "requested": render_dir is not None,
            "engine": (
                "microsoft_word" if render_dir is not None and sys.platform == "win32"
                else "libreoffice" if render_dir is not None
                else None
            ),
            "pdf": str(pdf_path.resolve()) if pdf_path else None,
            "png_pages": [str(path.resolve()) for path in rendered_pages],
            "visual_review_completed": False if render_dir is not None else None,
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-dir", required=True, type=Path, help="案件根目录")
    parser.add_argument("--template", type=Path, help="输出模板；默认仓库根目录模版.docx，不读取案件目录")
    parser.add_argument("--source-dir", type=Path, help="申请文件目录，默认 <case-dir>/02-申请文件")
    parser.add_argument("--output", type=Path, help="输出 DOCX 路径")
    parser.add_argument(
        "--work-dir",
        type=Path,
        help="报告目录；仅在视觉检查时同时保存 PDF/PNG",
    )
    parser.add_argument(
        "--visual-review",
        action="store_true",
        help="仅在用户明确要求视觉检查时使用：导出 PDF 并生成逐页 PNG",
    )
    parser.add_argument(
        "--no-render",
        action="store_true",
        help=argparse.SUPPRESS,  # 向后兼容；默认已不渲染
    )
    parser.add_argument(
        "--copy",
        choices=["review", "submission"],
        default="review",
        help="生成副本类型",
    )
    parser.add_argument(
        "--pending-decisions",
        type=Path,
        help="待决清单。审稿版以 Word 审阅批注写入对应位置；不改源稿，提交版不插入。",
    )
    parser.add_argument(
        "--comment-author",
        default=DEFAULT_COMMENT_AUTHOR,
        help=f"审稿版 Word 审阅批注作者名（默认 {DEFAULT_COMMENT_AUTHOR}）。",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    case_dir = args.case_dir.resolve()
    template = resolve_application_template(args.template)
    source_dir = (args.source_dir or case_dir / "02-申请文件").resolve()
    title_items = parse_specification(source_dir / "说明书.md")
    title = strip_pending_text(next(item.text for item in title_items if item.kind == "title"))
    safe_title = re.sub(r"[^\w\-\u4e00-\u9fff]", "_", title).strip("_")
    output = (args.output or case_dir / f"{safe_title}-专利申请文件.docx").resolve()
    work_dir = (
        args.work_dir
        or case_dir / "03-审查工作区" / f"docx组装-{datetime.now():%Y%m%d-%H%M%S}"
    ).resolve()
    if args.visual_review and args.no_render:
        raise ValueError("--visual-review 与兼容参数 --no-render 不能同时使用")
    render_dir = work_dir / "render" if args.visual_review else None

    report = build_document(
        source_dir,
        template,
        output,
        render_dir,
        args.copy,
        args.pending_decisions.resolve() if args.pending_decisions else None,
        comment_author=args.comment_author,
    )
    work_dir.mkdir(parents=True, exist_ok=True)
    report_path = work_dir / "docx-assembly-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {
        "output": str(output),
        "report": str(report_path),
        "status": report["status"],
        "visual_review_requested": report["render"]["requested"],
        **report["counts"],
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
