#!/usr/bin/env python3
"""将 cn-patent-agent-skills 安装到 Codex、Claude、Agents、Gemini 或自定义宿主目录。"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import install_codex_skill as _installer  # noqa: E402

TARGET_CHOICES = ("codex", "claude", "agents", "gemini", "custom")


def resolve_target_home(target: str, explicit_home: Path | None) -> Path:
    if explicit_home is not None:
        return explicit_home.expanduser().resolve()
    home = Path.home()
    if target == "codex":
        return Path(os.environ.get("CODEX_HOME", home / ".codex")).expanduser().resolve()
    if target == "claude":
        return (home / ".claude").resolve()
    if target == "agents":
        return (home / ".agents").resolve()
    if target == "gemini":
        return (home / ".gemini" / "config").resolve()
    raise ValueError("--target custom 必须同时传入 --home <目标目录>")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target",
        choices=TARGET_CHOICES,
        default="codex",
        help="目标 Agent 宿主（默认 codex；custom 需配合 --home）",
    )
    parser.add_argument("--home", type=Path, help="覆盖目标宿主根目录（其下会写入 vendor/ 与 skills/）")
    parser.add_argument("--source", type=Path, default=_SCRIPTS_DIR.parent, help="仓库根目录")
    parser.add_argument("--skip-deps", action="store_true", help="不创建运行时虚拟环境")
    parser.add_argument("--with-dev", action="store_true", help="同时安装 pytest/ruff 等开发依赖")
    parser.add_argument("--force", action="store_true", help="替换已有同名 Skill 和运行时")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        target_home = resolve_target_home(args.target, args.home)
        result = _installer.run_install(
            args.source,
            target_home,
            target_name=args.target,
            skip_deps=args.skip_deps,
            with_dev=args.with_dev,
            force=args.force,
        )
    except Exception as exc:
        print(f"安装失败：{exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
