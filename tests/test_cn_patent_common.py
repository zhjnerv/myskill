"""cn_patent_common 共享工具与分发策略单元测试。"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cn_patent_common import claims_parser, io_utils, package_policy  # noqa: E402


def test_resolve_under_handles_unresolved_base_and_rejects_escape(tmp_path):
    base = tmp_path / "case"
    base.mkdir()
    inside = base / "sub" / "doc.md"
    inside.parent.mkdir()
    inside.write_text("ok", encoding="utf-8")

    # 相对路径 base 与符号链接 base 都必须先规范化再比较
    resolved = io_utils.resolve_under(base / "sub" / "..", "sub/doc.md", "文档")
    assert resolved == inside.resolve()

    if os.name == "posix":
        link_base = tmp_path / "case-link"
        link_base.symlink_to(base)
        assert io_utils.resolve_under(link_base, "sub/doc.md", "文档") == inside.resolve()
        outside = tmp_path / "secret.txt"
        outside.write_text("secret", encoding="utf-8")
        escape_link = base / "escape.txt"
        escape_link.symlink_to(outside)
        with pytest.raises(ValueError, match="必须位于目录内"):
            io_utils.resolve_under(base, "escape.txt", "逃逸文件")

    with pytest.raises(ValueError, match="非空路径字符串"):
        io_utils.resolve_under(base, "   ", "空路径")

    with pytest.raises(ValueError, match="必须位于目录内"):
        io_utils.resolve_under(base, "../outside.txt", "越界文件")


def test_parse_numbered_claims_supports_fullwidth_and_validates_continuity():
    text = "# 权利要求书\n\n１．一种装置。\n2、根据权利要求1所述的装置，其特征在于，\n包括壳体。\n"
    parsed = claims_parser.parse_numbered_claims(
        text,
        require_heading=True,
        allow_cjk_digits=True,
        allow_alt_delimiters=True,
        require_contiguous=True,
        join_with=" ",
    )
    assert list(parsed) == [1, 2]
    assert parsed[1] == "一种装置。"
    assert "包括壳体。" in parsed[2]

    with pytest.raises(ValueError, match="编号重复"):
        claims_parser.parse_numbered_claims("1. 第一项。\n1. 重复项。\n")

    with pytest.raises(ValueError, match="编号不连续"):
        claims_parser.parse_numbered_claims(
            "# 权利要求书\n1. 第一项。\n3. 跳号项。\n",
            require_heading=True,
            require_contiguous=True,
        )


def test_write_atomic_and_feature_display_name(tmp_path):
    target = tmp_path / "nested" / "data.json"
    io_utils.write_atomic(target, b'{"ok":true}\n')
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}
    assert io_utils.sha256_file(target) == io_utils.sha256_bytes(b'{"ok":true}\n')

    assert io_utils.feature_display_name({"name": "双标识绑定", "statement": "详细描述"}) == "双标识绑定"
    assert io_utils.feature_display_name({"name": "F001", "statement": "按压断裂结构"}) == "按压断裂结构"
    assert io_utils.feature_display_name({"name": "F001"}) == "未命名区别特征"


def test_package_policy_allows_only_ci_workflows_and_checks_version_match(tmp_path):
    # 构建完整合成包
    pkg = tmp_path / "pkg"
    for rel in package_policy.required_package_files(ROOT):
        src = ROOT / rel
        dst = pkg / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    assert package_policy.check_package_integrity(pkg) == []

    # 放行 .github/workflows/ci.yml（仅在 repo 检查 distribution_only=False）
    ci_file = pkg / ".github" / "workflows" / "ci.yml"
    ci_file.parent.mkdir(parents=True)
    ci_file.write_text("name: CI\n", encoding="utf-8")
    _, repo_errors = package_policy.collect_source_files(pkg, distribution_only=False)
    assert repo_errors == []

    # 非 CI 目录下的 .yml 依然被拒绝
    bad_yml = pkg / ".playwright-mcp" / "page.yml"
    bad_yml.parent.mkdir(parents=True)
    bad_yml.write_text("snapshot: true\n", encoding="utf-8")
    _, bad_errors = package_policy.collect_source_files(pkg, distribution_only=False)
    assert any("page.yml" in err for err in bad_errors)

    # 版本号不一致必须被拦截
    claude_manifest = pkg / ".claude-plugin" / "plugin.json"
    data = json.loads(claude_manifest.read_text(encoding="utf-8"))
    data["version"] = "9.9.9"
    claude_manifest.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    integrity_errors = package_policy.check_package_integrity(pkg)
    assert any("包版本号不一致" in err for err in integrity_errors)
