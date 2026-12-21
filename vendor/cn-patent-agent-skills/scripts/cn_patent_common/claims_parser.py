"""统一的编号权利要求解析器（兼容全角数字与常见中文分隔符）。"""
from __future__ import annotations

import re

FULLWIDTH_TO_ASCII_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")
_CLAIM_HEAD_STRICT_RE = re.compile(r"^\s*(\d+)\.\s*(.*)$")
_CLAIM_HEAD_FLEX_RE = re.compile(r"^\s*([0-9０-９]+)\s*[\.．、:：]\s*(.*)$")


def parse_numbered_claims(
    text: str,
    *,
    require_heading: bool = False,
    allow_cjk_digits: bool = True,
    allow_alt_delimiters: bool = True,
    require_contiguous: bool = False,
    join_with: str = "\n",
    strip_continuation: bool = True,
    reject_leading_text: bool = False,
    error_cls: type[Exception] = ValueError,
) -> dict[int, str]:
    """解析编号权利要求文本为 ``{项号: 正文}``。

    不同阶段按需配置标题检查、编号连续性检查和续行拼接方式，但共用同一边界解析逻辑。
    """
    lines = text.replace("\r\n", "\n").splitlines()
    start_index = 0
    if require_heading:
        if not lines or lines[0].strip() != "# 权利要求书":
            raise error_cls("权利要求书缺少预期标题“# 权利要求书”")
        start_index = 1

    pattern = _CLAIM_HEAD_FLEX_RE if (allow_cjk_digits or allow_alt_delimiters) else _CLAIM_HEAD_STRICT_RE
    claims_parts: dict[int, list[str]] = {}
    order: list[int] = []
    current: int | None = None

    for line in lines[start_index:]:
        match = pattern.match(line)
        if match:
            raw_num = match.group(1)
            if not allow_cjk_digits and any(ch not in "0123456789" for ch in raw_num):
                match = None
        if match:
            number = int(match.group(1).translate(FULLWIDTH_TO_ASCII_DIGITS))
            if number in claims_parts:
                raise error_cls(f"权利要求编号重复：{number}")
            current = number
            order.append(number)
            body = match.group(2).strip() if strip_continuation else match.group(2)
            claims_parts[number] = [body]
        elif line.strip():
            if current is None:
                if reject_leading_text:
                    raise error_cls(f"首项权利要求之前出现无法识别的正文：{line[:80]}")
                continue
            claims_parts[current].append(line.strip() if strip_continuation else line)

    if require_heading and not order:
        raise error_cls("权利要求书中没有可识别的编号权利要求")
    if require_contiguous and order != list(range(1, len(order) + 1)):
        raise error_cls(f"权利要求编号不连续：{order}")

    return {
        number: join_with.join(parts).strip()
        for number, parts in claims_parts.items()
    }
