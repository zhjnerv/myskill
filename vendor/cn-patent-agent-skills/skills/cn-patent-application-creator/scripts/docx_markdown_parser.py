"""中国发明专利四文书 Markdown 解析与结构校验（仅使用标准库与 cn_patent_common）。"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

_REPO_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
if str(_REPO_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_REPO_SCRIPTS))
from cn_patent_common.claims_parser import parse_numbered_claims  # noqa: E402

SPEC_PARAGRAPH_NUMBER_RE = re.compile(r"^\[\d{4}\]\s*")
CLAIM_STEP_RE = re.compile(r"(?=S\d{3}\s*[：:])")
FIGURE_DESCRIPTION_RE = re.compile(r"^图\s*(\d+)\s*(?:为|是).+图[。.]$")
FIGURE_CITATION_RE = re.compile(r"(?:如|参见|结合)图\s*(\d+)\s*(?:所示|可见)?|图\s*(\d+)\s*(?:所示|中)")
PENDING_MARK_RE = re.compile(r"【待决-D(\d{3})】")
PENDING_BLOCK_RE = re.compile(r"【待决】.*?【/待决】", re.DOTALL)
CJK_RE = re.compile(r"[\u3400-\u9fff]")
DISPLAY_FORMULA_RE = re.compile(r"=")


@dataclass(frozen=True)
class SpecItem:
    kind: str
    text: str
    rows: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class FigureSpec:
    number: int
    title: str
    path: Path


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def markdown_blocks(path: Path) -> list[str]:
    text = read_text(path).strip()
    return [
        re.sub(r"\s*\n\s*", " ", block.strip())
        for block in re.split(r"\n\s*\n", text)
        if block.strip()
    ]


def parse_claims(path: Path) -> list[str]:
    claims_map = parse_numbered_claims(
        read_text(path),
        require_heading=True,
        allow_cjk_digits=True,
        allow_alt_delimiters=True,
        require_contiguous=True,
        join_with=" ",
        strip_continuation=True,
        reject_leading_text=True,
        error_cls=ValueError,
    )
    return [claims_map[number] for number in sorted(claims_map)]


def split_claim_paragraphs(text: str) -> list[str]:
    """将包含连续步骤标记的方法权利要求拆为模板中的多级段落。"""
    matches = list(re.finditer(r"S\d{3}\s*[：:]", text))
    if len(matches) < 2:
        return [text]
    prefix = text[:matches[0].start()].strip()
    steps = [part.strip() for part in CLAIM_STEP_RE.split(text[matches[0].start():]) if part.strip()]
    return ([prefix] if prefix else []) + steps


def _looks_like_display_formula_fallback(value: str) -> bool:
    text = value.strip()
    if text.startswith("$$") and text.endswith("$$"):
        text = text[2:-2].strip()
    if text.startswith("```math") and text.endswith("```"):
        text = text[len("```math") : -3].strip()
    text = text.removesuffix("。").strip()
    if not DISPLAY_FORMULA_RE.search(text):
        return False
    if len(text) > 500 or CJK_RE.search(text):
        return False
    return bool(re.search(r"[_^×*/()]", text))


def classify_spec_block(value: str, *, normalize_fn=None, looks_like_fn=None) -> SpecItem:
    text = SPEC_PARAGRAPH_NUMBER_RE.sub("", value.strip())
    norm = normalize_fn if normalize_fn is not None else (lambda s: s.strip().removeprefix("$$").removesuffix("$$").strip())
    check_display = looks_like_fn if looks_like_fn is not None else _looks_like_display_formula_fallback
    if text.startswith("$$") and text.endswith("$$"):
        return SpecItem("formula", norm(text))
    if text.startswith("```math") and text.endswith("```"):
        return SpecItem("formula", norm(text))
    if check_display(text):
        return SpecItem("formula", norm(text))
    return SpecItem("body", text)


TABLE_SEPARATOR_CELL_RE = re.compile(r"^:?-{1,}:?$")


def _split_table_row(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith(r"\|"):
        text = text[:-1]
    cells: list[str] = []
    buf: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        ch = text[index]
        # 表格行内只对转义竖线 \| 生效，保留 LaTeX 宏的反斜杠（如 \frac、\hat）。
        if ch == "\\" and index + 1 < length and text[index + 1] == "|":
            buf.append("|")
            index += 2
            continue
        if ch == "|":
            cells.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        index += 1
    cells.append("".join(buf).strip())
    return cells


def _is_table_row(line: str) -> bool:
    stripped = line.strip()
    return "|" in stripped and len(_split_table_row(stripped)) >= 2


def _is_table_separator(line: str, expected_cols: int) -> bool:
    if not _is_table_row(line):
        return False
    cells = _split_table_row(line)
    return len(cells) == expected_cols and all(
        bool(TABLE_SEPARATOR_CELL_RE.fullmatch(cell)) for cell in cells
    )


def parse_specification(path: Path, *, normalize_fn=None, looks_like_fn=None) -> list[SpecItem]:
    items: list[SpecItem] = []
    pending: list[str] = []
    math_fence: list[str] | None = None
    norm = normalize_fn if normalize_fn is not None else (lambda s: s.strip())

    def flush() -> None:
        if pending:
            items.append(
                classify_spec_block(
                    " ".join(line.strip() for line in pending),
                    normalize_fn=normalize_fn,
                    looks_like_fn=looks_like_fn,
                )
            )
            pending.clear()

    lines = read_text(path).splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if math_fence is not None:
            if line == "```":
                items.append(SpecItem("formula", norm(" ".join(math_fence))))
                math_fence = None
            else:
                math_fence.append(line)
            index += 1
            continue
        if line == "```math":
            flush()
            math_fence = []
            index += 1
            continue
        if not line:
            flush()
            index += 1
            continue
        if line.startswith("# "):
            flush()
            items.append(SpecItem("title", line[2:].strip()))
            index += 1
            continue
        if line.startswith("## "):
            flush()
            items.append(SpecItem("heading", line[3:].strip()))
            index += 1
            continue
        if line.startswith("### "):
            flush()
            items.append(SpecItem("heading", line[4:].strip()))
            index += 1
            continue
        if (
            _is_table_row(line)
            and index + 1 < len(lines)
            and _is_table_separator(lines[index + 1].strip(), len(_split_table_row(line)))
        ):
            flush()
            header_cells = _split_table_row(line)
            col_count = len(header_cells)
            rows: list[tuple[str, ...]] = [tuple(header_cells)]
            index += 2
            while index < len(lines):
                row_line = lines[index].strip()
                if not row_line or not _is_table_row(row_line):
                    break
                cells = _split_table_row(row_line)
                if len(cells) < col_count:
                    cells.extend([""] * (col_count - len(cells)))
                rows.append(tuple(cells[:col_count]))
                index += 1
            joined_text = "\n".join(" | ".join(row) for row in rows)
            items.append(SpecItem("table", joined_text, rows=tuple(rows)))
            continue
        pending.append(line)
        index += 1
    if math_fence is not None:
        raise ValueError("说明书存在未闭合的 ```math 代码块")
    flush()
    if not items or items[0].kind != "title":
        raise ValueError("说明书缺少一级标题形式的发明名称")
    return items


def parse_abstract(path: Path) -> tuple[str, int]:
    blocks = markdown_blocks(path)
    if not blocks or not blocks[0].startswith("# "):
        raise ValueError("说明书摘要缺少一级标题")
    figure_number: int | None = None
    body: list[str] = []
    for block in blocks[1:]:
        match = re.fullmatch(r"摘要附图：图(\d+)[。.]?", block)
        if match:
            figure_number = int(match.group(1))
        else:
            body.append(block)
    if len(body) != 1:
        raise ValueError(f"预期一个摘要正文段落，实际为 {len(body)} 个")
    if figure_number is None:
        raise ValueError("说明书摘要未指定“摘要附图：图N。”")
    abstract_text = body[0]
    title_marks = PENDING_MARK_RE.findall(blocks[0])
    if title_marks:
        prefix = "".join(
            f"【待决-D{mark}】" for mark in title_marks if f"【待决-D{mark}】" not in abstract_text
        )
        abstract_text = prefix + abstract_text
    return abstract_text, figure_number


def resolve_figure_path(index_path: Path, raw_target: str) -> Path:
    target = Path(raw_target)
    candidate = (index_path.parent / target).resolve()
    if candidate.suffix.lower() == ".svg":
        png = candidate.with_suffix(".png")
        if png.is_file():
            candidate = png
    if not candidate.is_file():
        raise FileNotFoundError(f"附图文件不存在：{candidate}")
    if candidate.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
        raise ValueError(f"Word 组装仅接受 PNG/JPEG 发布图：{candidate}")
    return candidate


def parse_figures(path: Path) -> list[FigureSpec]:
    heading_re = re.compile(r"^##\s+图(\d+)\s+(.+)$")
    image_re = re.compile(r"^!\[[^]]*]\(([^)]+)\)$")
    current: tuple[int, str] | None = None
    figures: list[FigureSpec] = []
    for raw in read_text(path).splitlines():
        line = raw.strip()
        heading = heading_re.match(line)
        if heading:
            current = (int(heading.group(1)), heading.group(2).strip())
            continue
        image = image_re.match(line)
        if image and current is not None:
            figures.append(
                FigureSpec(
                    number=current[0],
                    title=current[1],
                    path=resolve_figure_path(path, image.group(1)),
                )
            )
            current = None
    numbers = [figure.number for figure in figures]
    if not figures or numbers != list(range(1, len(figures) + 1)):
        raise ValueError(f"说明书附图编号不连续：{numbers}")
    return figures


def validate_specification_structure(items: list[SpecItem], figures: list[FigureSpec]) -> None:
    """校验附图说明和具体实施方式组织（兼容分节式与单脉络式 single_flow）。"""
    headings = [(index, item.text) for index, item in enumerate(items) if item.kind == "heading"]
    by_name = {text: index for index, text in headings}
    if "附图说明" not in by_name or "具体实施方式" not in by_name:
        raise ValueError("说明书缺少附图说明或具体实施方式")
    drawing_start = by_name["附图说明"] + 1
    implementation_start = by_name["具体实施方式"]
    drawing_items = items[drawing_start:implementation_start]
    descriptions: list[tuple[int, str]] = []
    reference_sign_lines = []
    for item in drawing_items:
        if item.kind != "body":
            raise ValueError("附图说明中只允许图名句和一段附图标记说明")
        if item.text.startswith("图中："):
            reference_sign_lines.append(item.text)
            continue
        match = FIGURE_DESCRIPTION_RE.fullmatch(item.text)
        if match is None or "；" in item.text or len(item.text) > 80:
            raise ValueError(f"附图说明必须一图一句且不得展开解释：{item.text[:80]}")
        descriptions.append((int(match.group(1)), item.text))
    expected_numbers = [figure.number for figure in figures]
    if [number for number, _ in descriptions] != expected_numbers:
        raise ValueError(f"附图说明图号必须与说明书附图一致：{[number for number, _ in descriptions]} != {expected_numbers}")
    if len(reference_sign_lines) != 1:
        raise ValueError("附图说明必须且只能包含一段以“图中：”开头的附图标记说明")

    implementation_items = items[implementation_start + 1:]
    if len(implementation_items) < 2:
        raise ValueError("具体实施方式缺少引导段或实施例正文")
    intro = implementation_items[0]
    if intro.kind != "body" or "实施例" not in intro.text or "附图" not in intro.text:
        raise ValueError("具体实施方式标题后必须先有说明结合附图描述具体实施例的引导段")
    tail_items = implementation_items[1:]
    embodiment_headings = [
        item for item in tail_items
        if item.kind == "heading" and re.match(r"^实施例\s*\d+", item.text)
    ]
    if embodiment_headings:
        if len(tail_items) < 2:
            raise ValueError("具体实施方式缺少实施例1标题或实施例正文")
        example_heading = tail_items[0]
        if example_heading.kind != "heading" or not re.fullmatch(r"实施例\s*1[。.]?", example_heading.text):
            raise ValueError("具体实施方式引导段后必须有明显的“实施例1。”标题")
        embodiment_items = tail_items[1:]
    else:
        embodiment_items = tail_items
    embodiment_text = "\n".join(
        item.text for item in embodiment_items if item.kind in {"body", "table"}
    )
    if not embodiment_text.strip():
        raise ValueError("具体实施方式缺少实施例正文")
    cited = {
        int(first or second)
        for first, second in FIGURE_CITATION_RE.findall(embodiment_text)
        if first or second
    }
    missing = sorted(set(expected_numbers) - cited)
    if missing:
        raise ValueError(f"实施例正文必须结合附图逐图说明，缺少引用：{missing}")
