#!/usr/bin/env python3
"""使用项目虚拟环境执行仓库内 Python 脚本，必要时显式允许纯标准库脚本回退到系统 Python。"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

ALLOW_SYSTEM_ENV = "CN_PATENT_ALLOW_SYSTEM_PYTHON"
DOCX_OR_IMAGE_SCRIPTS = frozenset({
    "assemble_application_docx.py",
    "export_patent_drawio.py",
    "verify_patent_drawings.py",
    "check_stability_evidence.py",
    "verify_drawing_docx_delivery.py",
})
REQUIRED_OPTIONAL_MODULES = ("docx", "lxml", "PIL")


def _python_usable(python: Path) -> bool:
    if not python.is_file():
        return False
    try:
        res = subprocess.run(
            [str(python), "-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0


def _current_has_docx_deps() -> bool:
    return all(importlib.util.find_spec(name) is not None for name in REQUIRED_OPTIONAL_MODULES)


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    allow_system = os.environ.get(ALLOW_SYSTEM_ENV) == "1"
    if raw_args and raw_args[0] == "--allow-system-python":
        allow_system = True
        raw_args = raw_args[1:]
    if not raw_args:
        print("用法：run_python.py [--allow-system-python] <仓库内脚本> [参数...]", file=sys.stderr)
        return 3
    root = Path(__file__).resolve().parents[1]
    target = Path(raw_args[0]).expanduser().resolve()
    try:
        target.relative_to(root)
    except ValueError:
        print(f"拒绝执行仓库外脚本：{target}", file=sys.stderr)
        return 3
    if not target.is_file():
        print(f"脚本不存在：{target}", file=sys.stderr)
        return 3

    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if _python_usable(python):
        os.execv(str(python), [str(python), str(target), *raw_args[1:]])
        return 0

    reason = f"项目虚拟环境不存在或不可用：{python}"
    if allow_system and sys.version_info >= (3, 10):
        needs_deps = target.name in DOCX_OR_IMAGE_SCRIPTS
        if not needs_deps or _current_has_docx_deps():
            os.execv(sys.executable, [sys.executable, str(target), *raw_args[1:]])
            return 0
        print(
            f"{reason}；且 {target.name} 需要 DOCX/图像依赖（{', '.join(REQUIRED_OPTIONAL_MODULES)}），"
            f"请先运行 python3 {root / 'scripts/install_skills.py'}",
            file=sys.stderr,
        )
        return 3

    print(
        f"{reason}；请先运行 python3 {root / 'scripts/install_skills.py'} 重建运行环境，"
        f"或对纯标准库脚本显式设置 {ALLOW_SYSTEM_ENV}=1 / 传入 --allow-system-python",
        file=sys.stderr,
    )
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
