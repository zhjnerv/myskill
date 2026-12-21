"""将专利申请文件中的线性公式与兼容 LaTeX 符号编译为 Word 原生 OMML 结构。"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

CJK_RE = re.compile(r"[\u3400-\u9fff]")
DISPLAY_FORMULA_RE = re.compile(r"=")
INLINE_EXPLICIT_RE = re.compile(r"\$([^$\n]+)\$")
INLINE_EQUATION_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"[A-Za-z][A-Za-z0-9_]*(?:_(?:[A-Za-z0-9]+|\([A-Za-z0-9+\-]+\)))?"
    r"(?:\([^，。；\s]*\))?="
    r"[A-Za-z0-9_()+\-*/×^.,≈]+"
)
IDENTIFIER_RE = re.compile(r"[A-Za-z]+(?:_(?:[A-Za-z0-9]+|\([A-Za-z0-9+\-]+\)))*")

LATEX_SYMBOL_MACROS: dict[str, str] = {
    # 希腊字母
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ",
    "varsigma": "ς", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ",
    "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π",
    "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    # 大型运算符（注意 \sum 用 U+2211 ∑，不用希腊 Σ）
    "sum": "∑", "prod": "∏", "int": "∫", "oint": "∮", "bigcup": "⋃", "bigcap": "⋂",
    # 二元运算符
    "cdot": "·", "times": "×", "div": "÷", "pm": "±", "mp": "∓", "ast": "*", "star": "★",
    "circ": "∘", "bullet": "•", "oplus": "⊕", "otimes": "⊗", "cap": "∩", "cup": "∪",
    "land": "∧", "wedge": "∧", "lor": "∨", "vee": "∨", "lnot": "¬", "neg": "¬", "setminus": "∖",
    # 关系符
    "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠", "equiv": "≡",
    "approx": "≈", "sim": "∼", "simeq": "≃", "cong": "≅", "propto": "∝", "ll": "≪", "gg": "≫",
    "in": "∈", "notin": "∉", "ni": "∋", "subset": "⊂", "subseteq": "⊆", "supset": "⊃",
    "supseteq": "⊇", "perp": "⊥", "parallel": "∥", "mid": "|",
    # 逻辑与集合
    "forall": "∀", "exists": "∃", "nexists": "∄", "emptyset": "∅", "varnothing": "∅",
    "infty": "∞", "partial": "∂", "nabla": "∇",
    # 箭头
    "leftarrow": "←", "gets": "←", "rightarrow": "→", "to": "→", "uparrow": "↑", "downarrow": "↓",
    "leftrightarrow": "↔", "Leftarrow": "⇐", "Rightarrow": "⇒", "Uparrow": "⇑", "Downarrow": "⇓",
    "Leftrightarrow": "⇔", "mapsto": "↦",
    # 定界与省略
    "langle": "⟨", "rangle": "⟩", "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉",
    "ldots": "…", "dots": "…", "cdots": "⋯", "vdots": "⋮", "ddots": "⋱",
    # 尺寸与间距提示：\left \right 无输出，\quad \qquad 为单空格
    "left": "", "right": "", "quad": " ", "qquad": " ",
}
# 函数名宏：去掉反斜杠后保留为普通标识符（\max_{w} -> max_{w}）
LATEX_OPERATOR_NAME_MACROS = frozenset({
    "max", "min", "arg", "argmax", "argmin", "log", "ln", "lg", "exp", "sin", "cos", "tan",
    "cot", "sec", "csc", "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "lim", "sup",
    "inf", "det", "dim", "gcd", "deg", "Pr", "mod", "bmod",
})
# 结构宏与修饰宏由 FormulaParser 直接编译为原生 OMML 节点。
LATEX_STRUCTURAL_MACROS = frozenset({
    "frac", "sqrt", "text", "mathrm", "mathbf", "hat", "bar", "tilde", "vec",
})
TEXT_ARG_MACROS = frozenset({"text", "mathrm", "mathbf"})
ACCENT_CHARS = {
    "hat": "\u0302",
    "bar": "\u0304",
    "tilde": "\u0303",
    "vec": "\u20d7",
}
# 非字母转义：\{ \} \| 是可见字面字符；\, \; \: 为细空格；\! 为负空格。注意：\_ 故意不在表中。
LATEX_LITERAL_ESCAPES = {"\\{": "{", "\\}": "}", "\\|": "|", "\\,": " ", "\\;": " ", "\\:": " ", "\\!": ""}
LATEX_MACRO_RE = re.compile(r"\\([A-Za-z]+)")
LATEX_RESIDUAL_RE = re.compile(r"\\(?:[A-Za-z]+|.)?", re.DOTALL)


@dataclass(frozen=True)
class MathSpec:
    linear: str


class MathRegistry:
    def __init__(self) -> None:
        self.specs: list[MathSpec] = []

    def add(self, linear: str) -> str:
        value = normalize_formula(linear)
        if not value:
            raise ValueError("公式内容为空")
        self.specs.append(MathSpec(linear=value))
        return value


@dataclass(frozen=True)
class FormulaNode:
    kind: str
    value: str = ""
    children: tuple["FormulaNode", ...] = ()


FORMULA_TOKEN_RE = re.compile(
    r"\s*(?:"
    r"(?P<macro>\\[A-Za-z]+)|"
    r"(?P<number>\d+(?:\.\d+)?)|"
    r"(?P<identifier>[A-Za-zΑ-Ωα-ω]+)|"
    r"(?P<operator>[_=+\-×*/^≈<>≤≥(),\[\]{}])|"
    r"(?P<other>.)"
    r")",
    re.DOTALL,
)


def _replace_latex_macro(match: re.Match[str]) -> str:
    name = match.group(1)
    if name in LATEX_SYMBOL_MACROS:
        return LATEX_SYMBOL_MACROS[name]
    if name in LATEX_OPERATOR_NAME_MACROS:
        return name
    return match.group(0)  # 结构宏与未知宏原样保留，由白名单与残留检查处理


def normalize_formula(value: str) -> str:
    text = value.strip()
    if text.startswith("$$") and text.endswith("$$"):
        text = text[2:-2].strip()
    if text.startswith("```math") and text.endswith("```"):
        text = text[len("```math") : -3].strip()
    text = LATEX_MACRO_RE.sub(_replace_latex_macro, text)
    for escape, literal in LATEX_LITERAL_ESCAPES.items():
        text = text.replace(escape, literal)
    if "\\" in text:
        residuals = LATEX_RESIDUAL_RE.findall(text)
        unsupported = sorted({
            token for token in residuals
            if not (token.startswith("\\") and token[1:] in LATEX_STRUCTURAL_MACROS)
        })
        if unsupported:
            raise ValueError(
                "公式包含组装器不支持的 LaTeX 宏或转义：" + "、".join(unsupported)
                + "；请改写为 a/b、x_{i}、x^{2}、Unicode 符号或支持的 \\frac/\\sqrt/\\text/\\hat/\\bar/\\tilde/\\vec。"
            )
    return text.removesuffix("。").strip()


def looks_like_display_formula(value: str) -> bool:
    text = normalize_formula(value)
    if not DISPLAY_FORMULA_RE.search(text):
        return False
    if len(text) > 500 or CJK_RE.search(text):
        return False
    return bool(re.search(r"[_^×*/()]", text))


class FormulaParser:
    """把本项目使用的线性公式子集解析为可结构化输出的语法树。"""

    RELATIONS = {"=", "≈", "<", ">", "≤", "≥"}
    ADDITIVE = {"+", "-"}
    MULTIPLICATIVE = {"×", "*"}
    OPEN_TO_CLOSE = {"(": ")", "[": "]", "{": "}"}

    @staticmethod
    def _tokenize(source: str) -> list[str]:
        tokens: list[str] = []
        pos = 0
        length = len(source)
        while pos < length:
            while pos < length and source[pos].isspace():
                pos += 1
            if pos >= length:
                break
            match = FORMULA_TOKEN_RE.match(source, pos)
            if match is None:
                raise ValueError(f"公式在位置 {pos} 无法分词")
            kind = match.lastgroup
            value = match.group(kind)
            pos = match.end()
            if kind == "macro" and value[1:] in TEXT_ARG_MACROS:
                while pos < length and source[pos].isspace():
                    pos += 1
                if pos >= length or source[pos] != "{":
                    raise ValueError(f"宏 {value} 缺少花括号参数")
                depth = 0
                start = pos + 1
                cursor = pos
                while cursor < length:
                    ch = source[cursor]
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth == 0:
                            break
                    cursor += 1
                if depth != 0:
                    raise ValueError(f"宏 {value} 的花括号参数未闭合")
                content = source[start:cursor]
                if "\\" in content:
                    raise ValueError(f"宏 {value} 内包含未支持的反斜杠转义：{content}")
                tokens.append(f"\x00TEXT:{content}")
                pos = cursor + 1
                continue
            tokens.append(value)
        return tokens

    def __init__(self, source: str) -> None:
        self.tokens = self._tokenize(source)
        self.index = 0

    def current(self) -> str | None:
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def take(self) -> str:
        token = self.current()
        if token is None:
            raise ValueError("公式意外结束")
        self.index += 1
        return token

    def parse(self) -> FormulaNode:
        if not self.tokens:
            raise ValueError("公式内容为空")
        node = self.parse_relation(set())
        if self.current() is not None:
            raise ValueError(f"公式含无法解析的剩余内容：{''.join(self.tokens[self.index:])}")
        return node

    @staticmethod
    def sequence(items: list[FormulaNode]) -> FormulaNode:
        compact: list[FormulaNode] = []
        for item in items:
            if item.kind == "sequence":
                compact.extend(item.children)
            else:
                compact.append(item)
        if len(compact) == 1:
            return compact[0]
        return FormulaNode("sequence", children=tuple(compact))

    def parse_relation(self, stop: set[str]) -> FormulaNode:
        items = [self.parse_additive(stop | self.RELATIONS)]
        while self.current() in self.RELATIONS and self.current() not in stop:
            items.append(FormulaNode("text", self.take()))
            items.append(self.parse_additive(stop | self.RELATIONS))
        return self.sequence(items)

    def parse_additive(self, stop: set[str]) -> FormulaNode:
        items = [self.parse_multiplicative(stop | self.ADDITIVE)]
        while self.current() in self.ADDITIVE and self.current() not in stop:
            items.append(FormulaNode("text", self.take()))
            items.append(self.parse_multiplicative(stop | self.ADDITIVE))
        return self.sequence(items)

    def parse_multiplicative(self, stop: set[str]) -> FormulaNode:
        items = [self.parse_scripted(stop | self.MULTIPLICATIVE | {"/"})]
        while self.current() is not None and self.current() not in stop:
            token = self.current()
            if token in self.MULTIPLICATIVE:
                items.append(FormulaNode("text", self.take()))
                items.append(self.parse_scripted(stop | self.MULTIPLICATIVE | {"/"}))
            elif token == "/":
                self.take()
                numerator = self.sequence(items)
                denominator = self.parse_scripted(stop | self.MULTIPLICATIVE | {"/"})
                items = [FormulaNode("fraction", children=(numerator, denominator))]
            elif token in self.RELATIONS or token in self.ADDITIVE or token in {')', ']', '}'}:
                break
            else:
                # 函数调用、相邻括号和省略乘号均按相邻数学对象保留。
                items.append(self.parse_scripted(stop | self.MULTIPLICATIVE | {"/"}))
        return self.sequence(items)

    def parse_scripted(self, stop: set[str]) -> FormulaNode:
        base = self.parse_primary(stop | {"_", "^"})
        subscript: FormulaNode | None = None
        superscript: FormulaNode | None = None
        while self.current() in {"_", "^"}:
            operator = self.take()
            script = self.parse_script_argument(stop)
            if operator == "_":
                if subscript is not None:
                    raise ValueError("同一公式对象出现重复下标")
                subscript = script
            else:
                if superscript is not None:
                    raise ValueError("同一公式对象出现重复上标")
                superscript = script
        if subscript is not None and superscript is not None:
            return FormulaNode("subsup", children=(base, subscript, superscript))
        if subscript is not None:
            return FormulaNode("subscript", children=(base, subscript))
        if superscript is not None:
            return FormulaNode("superscript", children=(base, superscript))
        return base

    def parse_script_argument(self, stop: set[str]) -> FormulaNode:
        token = self.current()
        if token in self.OPEN_TO_CLOSE:
            opening = self.take()
            closing = self.OPEN_TO_CLOSE[opening]
            value = self.parse_relation({closing})
            if self.current() != closing:
                raise ValueError(f"公式下标/上标缺少闭合符号 {closing}")
            self.take()
            return value
        return self.parse_primary(stop)

    def _parse_braced_group(self, label: str) -> FormulaNode:
        if self.current() != "{":
            raise ValueError(f"{label} 缺少左花括号 {{")
        self.take()
        node = self.parse_relation({"}"})
        if self.current() != "}":
            raise ValueError(f"{label} 缺少右花括号 }}")
        self.take()
        return node

    def _parse_macro(self, macro: str, stop: set[str]) -> FormulaNode:
        name = macro[1:]
        if name == "frac":
            numerator = self._parse_braced_group(r"\frac 分子")
            denominator = self._parse_braced_group(r"\frac 分母")
            return FormulaNode("fraction", children=(numerator, denominator))
        if name == "sqrt":
            if self.current() == "[":
                self.take()
                degree = self.parse_relation({"]"})
                if self.current() != "]":
                    raise ValueError(r"\sqrt 根指数缺少右方括号 ]")
                self.take()
                radicand = self._parse_braced_group(r"\sqrt 被开方数")
                return FormulaNode("radical", children=(degree, radicand))
            radicand = self._parse_braced_group(r"\sqrt 被开方数")
            return FormulaNode("radical", children=(radicand,))
        if name in ACCENT_CHARS:
            if self.current() == "{":
                target = self._parse_braced_group(macro)
            else:
                target = self.parse_primary(stop)
            return FormulaNode("accent", value=ACCENT_CHARS[name], children=(target,))
        raise ValueError(f"不支持的公式宏：{macro}")

    def parse_primary(self, stop: set[str]) -> FormulaNode:
        token = self.current()
        if token is None or token in stop:
            raise ValueError(f"公式在 {token!r} 前缺少操作数")
        if token.startswith("\x00TEXT:"):
            self.take()
            return FormulaNode("plain_text", value=token[6:])
        if token.startswith("\\") and len(token) > 1 and token[1:].isalpha():
            return self._parse_macro(self.take(), stop)
        if token in self.OPEN_TO_CLOSE:
            opening = self.take()
            closing = self.OPEN_TO_CLOSE[opening]
            value = self.parse_relation({closing})
            if self.current() != closing:
                raise ValueError(f"公式缺少闭合符号 {closing}")
            self.take()
            return FormulaNode("delimiter", value=opening + closing, children=(value,))
        if token in {')', ']', '}'}:
            raise ValueError(f"公式出现多余闭合符号 {token}")
        return FormulaNode("text", self.take())


def _math_element(name: str):
    return OxmlElement(f"m:{name}")


def _math_container(name: str, node: FormulaNode):
    container = _math_element(name)
    for child in render_formula_node(node):
        container.append(child)
    return container


def _math_run(text: str, *, normal: bool = False):
    run = _math_element("r")
    if normal:
        rpr = _math_element("rPr")
        rpr.append(_math_element("nor"))
        run.append(rpr)
    value = _math_element("t")
    value.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    value.text = text
    run.append(value)
    return run


def render_formula_node(node: FormulaNode) -> list:
    if node.kind == "text":
        return [_math_run(node.value)]
    if node.kind == "plain_text":
        return [_math_run(node.value, normal=True)]
    if node.kind == "sequence":
        result: list = []
        for child in node.children:
            result.extend(render_formula_node(child))
        return result
    if node.kind == "fraction":
        fraction = _math_element("f")
        fraction.append(_math_container("num", node.children[0]))
        fraction.append(_math_container("den", node.children[1]))
        return [fraction]
    if node.kind == "radical":
        radical = _math_element("rad")
        rad_pr = _math_element("radPr")
        if len(node.children) == 1:
            deg_hide = _math_element("degHide")
            deg_hide.set(qn("m:val"), "1")
            rad_pr.append(deg_hide)
            radical.append(rad_pr)
            radical.append(_math_element("deg"))
            radical.append(_math_container("e", node.children[0]))
        else:
            radical.append(rad_pr)
            radical.append(_math_container("deg", node.children[0]))
            radical.append(_math_container("e", node.children[1]))
        return [radical]
    if node.kind == "accent":
        accent = _math_element("acc")
        acc_pr = _math_element("accPr")
        chr_elem = _math_element("chr")
        chr_elem.set(qn("m:val"), node.value)
        acc_pr.append(chr_elem)
        accent.append(acc_pr)
        accent.append(_math_container("e", node.children[0]))
        return [accent]
    if node.kind == "subscript":
        scripted = _math_element("sSub")
        scripted.append(_math_container("e", node.children[0]))
        scripted.append(_math_container("sub", node.children[1]))
        return [scripted]
    if node.kind == "superscript":
        scripted = _math_element("sSup")
        scripted.append(_math_container("e", node.children[0]))
        scripted.append(_math_container("sup", node.children[1]))
        return [scripted]
    if node.kind == "subsup":
        scripted = _math_element("sSubSup")
        scripted.append(_math_container("e", node.children[0]))
        scripted.append(_math_container("sub", node.children[1]))
        scripted.append(_math_container("sup", node.children[2]))
        return [scripted]
    if node.kind == "delimiter":
        delimiter = _math_element("d")
        properties = _math_element("dPr")
        begin = _math_element("begChr")
        begin.set(qn("m:val"), node.value[0])
        end = _math_element("endChr")
        end.set(qn("m:val"), node.value[1])
        properties.extend((begin, end))
        delimiter.append(properties)
        delimiter.append(_math_container("e", node.children[0]))
        return [delimiter]
    raise ValueError(f"未知公式节点：{node.kind}")


def build_omath(linear: str):
    """生成可由 Word/LibreOffice 编辑的原生 OMML 公式对象。"""

    root = _math_element("oMath")
    node = FormulaParser(normalize_formula(linear)).parse()
    for child in render_formula_node(node):
        root.append(child)
    return root


def append_omath(paragraph, registry: MathRegistry, linear: str) -> None:
    value = registry.add(linear)
    paragraph._p.append(build_omath(value))


def extract_function_calls(formula: str) -> set[str]:
    calls: set[str] = set()
    for match in re.finditer(r"[A-Za-z][A-Za-z0-9_]*\(", formula):
        start = match.start()
        depth = 0
        for index in range(match.end() - 1, len(formula)):
            char = formula[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    calls.add(formula[start : index + 1])
                    break
    return calls


def collect_math_symbols(items: Iterable) -> tuple[str, ...]:
    symbols: set[str] = set()
    for item in items:
        if item.kind != "formula":
            continue
        symbols.update(IDENTIFIER_RE.findall(item.text))
        symbols.update(extract_function_calls(item.text))
    # 常量和函数名也可作为公式对象；数字与运算符不单独提取。
    return tuple(sorted((value for value in symbols if value), key=len, reverse=True))


def tokenize_inline_math(text: str, symbols: tuple[str, ...]) -> list[tuple[bool, str]]:
    """把正文拆成普通文字与需要转为 OMath 的线性表达式。"""
    explicit: list[tuple[int, int, str]] = [
        (match.start(), match.end(), match.group(1)) for match in INLINE_EXPLICIT_RE.finditer(text)
    ]
    symbol_pattern = None
    if symbols:
        symbol_pattern = re.compile(
            r"(?<![A-Za-z0-9_])(?:"
            + "|".join(re.escape(value) for value in symbols)
            + r")(?![A-Za-z0-9_])"
        )

    spans: list[tuple[int, int, str]] = list(explicit)
    protected = [(start, end) for start, end, _ in explicit]

    def overlaps(start: int, end: int) -> bool:
        return any(start < other_end and end > other_start for other_start, other_end in protected)

    for match in INLINE_EQUATION_RE.finditer(text):
        if not overlaps(match.start(), match.end()):
            spans.append((match.start(), match.end(), match.group(0)))
            protected.append((match.start(), match.end()))
    if symbol_pattern is not None:
        for match in symbol_pattern.finditer(text):
            if not overlaps(match.start(), match.end()):
                spans.append((match.start(), match.end(), match.group(0)))
                protected.append((match.start(), match.end()))

    spans.sort(key=lambda item: item[0])
    result: list[tuple[bool, str]] = []
    cursor = 0
    for start, end, formula in spans:
        if start < cursor:
            continue
        if start > cursor:
            result.append((False, text[cursor:start]))
        result.append((True, formula))
        cursor = end
    if cursor < len(text):
        result.append((False, text[cursor:]))
    return result or [(False, text)]
