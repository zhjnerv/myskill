"""共享的分发边界与包完整性策略，供安装器与包验证器共同加载。"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

PLUGIN_NAME = "cn-patent-agent-skills"

REQUIRED_SKILLS = (
    "cn-patent-workflow", "cn-patent-application-creator", "cn-patent-claims-analyzer",
    "cn-patent-diagram-generator", "cn-patent-formalities-reviewer", "cn-patent-reviewer",
    "cn-patent-specification-reviewer",
)
RUNTIME_ENTRIES = (
    ".claude-plugin", ".codex-plugin", "assets", "references", "scripts", "skills",
    "AGENTS.md", "CHANGELOG.md", "LICENSE", "README.md", "pyproject.toml",
    "模版.docx",
)
SOURCE_SUFFIXES = frozenset({".py", ".md", ".json", ".toml", ".txt"})
ROOT_TEXT_FILES = frozenset({"LICENSE", ".gitignore", ".gitattributes"})
APPROVED_BINARY_ASSETS = frozenset({"模版.docx"})
CACHE_DIRS = frozenset({".git", ".venv", "venv", ".pytest_cache", ".ruff_cache", "__pycache__"})
LOCAL_DIRS = frozenset({".local-case-archive", "archive", "dist", "build", "tmp", "temp"})
CI_WORKFLOW_PREFIX = ".github/workflows/"
CI_WORKFLOW_SUFFIXES = frozenset({".yml", ".yaml"})

LEGAL_INDEX_SCHEMA = "cn-patent-legal-source-index/v1"
LEGAL_SOURCE_FILES = {
    "patent_law": "专利法(2020-10-17).md",
    "implementing_rules": "专利法实施细则(2023-12-21).md",
    "examination_guide_full": "审查指南2026MD/guide-full.md",
}

COMMON_RUNTIME_FILES = (
    "scripts/cn_patent_common/__init__.py",
    "scripts/cn_patent_common/io_utils.py",
    "scripts/cn_patent_common/claims_parser.py",
    "scripts/cn_patent_common/package_policy.py",
)

# 各 Skill 当前真实脚本。不把示例、legacy 对照和稳定性样本写进必需清单；
# 法源分章跟着 source-index.json 走，不在这里逐个写死文件名。
REQUIRED_SKILL_SCRIPTS = {
    "cn-patent-workflow": ("workflow_plan.py",),
    "cn-patent-application-creator": (
        "analyze_template_style.py", "assemble_application_docx.py", "build_feature_ledger.py",
        "check_stage_gate.py", "cn_drafting_io.py", "collect_pending_decisions.py",
        "docx_markdown_parser.py", "docx_omml_math.py",
        "generate_search_query.py", "merge_template_styles.py", "pending_file.py",
        "rank_template_candidates.py", "read_pending_file.py", "scaffold_contracts.py", "style_applicator.py",
        "template_style_contract.py", "validate_claim_architecture.py",
        "validate_inventive_step_map.py", "validate_red_team_report.py", "verify_docx_assembly.py",
    ),
    "cn-patent-claims-analyzer": ("check_claims_cn.py",),
    "cn-patent-diagram-generator": (
        "analyze_drawing_reference.py", "check_stability_evidence.py", "export_patent_drawio.py",
        "sanitize_drawing_reference.py", "validate_drawing_brief.py",
        "validate_drawing_style_brief.py", "verify_drawing_docx_delivery.py",
        "verify_patent_drawings.py",
    ),
    "cn-patent-formalities-reviewer": ("check_formalities_cn.py",),
    "cn-patent-reviewer": ("build_review_bundle.py", "cn_contract.py", "verify_review_bundle.py"),
    "cn-patent-specification-reviewer": ("build_support_matrix_cn.py",),
}

# 跨 Skill 的必要合同：审查规范是脚本按路径加载的，其余三个是现行流程/附图合同。
REQUIRED_CONTRACTS = (
    ("skills/cn-patent-reviewer/references/cn-review-contract-v2.json",
     "schema_version", "cn-patent-review-contract/v2"),
    ("skills/cn-patent-workflow/references/workflow-plan-schema-v1.json",
     "$id", "cn-patent-workflow-plan/v1"),
    ("skills/cn-patent-diagram-generator/references/patent-drawing-brief-schema-v4.json",
     "$id", "cn-patent-drawing-brief/v4"),
    ("skills/cn-patent-diagram-generator/references/drawing-style-brief-schema.json",
     "$id", "cn-patent-drawing-style-brief/v1"),
)

OPTIONAL_REQUIRED_DATA_FILES: tuple[str, ...] = (
    "scripts/install_skills.py",
    "skills/cn-patent-application-creator/references/search-glossary.json",
)


def is_local_directory(name: str) -> bool:
    return name.lower() in LOCAL_DIRS or name.lower().endswith("-workspace")


def _is_ci_workflow_file(relative: Path, path: Path) -> bool:
    posix = relative.as_posix()
    return (
        posix.startswith(CI_WORKFLOW_PREFIX)
        and path.suffix.lower() in CI_WORKFLOW_SUFFIXES
        and len(PurePosixPath(posix).parts) == 3
    )


def collect_source_files(root: Path, *, distribution_only: bool = True) -> tuple[list[Path], list[str]]:
    """返回可读/可复制文件及阻断错误；不跟随链接，不读取被拒绝目录或文件。"""
    files: list[Path] = []
    errors: list[str] = []

    def visit(path: Path) -> None:
        relative = path.relative_to(root)
        try:
            if path.is_symlink():
                errors.append(f"分发边界不允许符号链接：{relative}")
            elif path.is_dir():
                if path.name in CACHE_DIRS or path.name.endswith(".egg-info"):
                    return
                if is_local_directory(path.name):
                    errors.append(f"分发树内存在本地归档/临时目录：{relative}")
                    return
                for child in sorted(path.iterdir()):
                    visit(child)
            elif path.name == ".git" and path.parent == root:
                # 链接工作树根上的 .git 是 gitdir 指针文件，不是待分发资产。
                return
            elif not path.is_file():
                errors.append(f"不是普通源文件：{relative}")
            elif (
                path.suffix.lower() not in SOURCE_SUFFIXES
                and str(relative) not in ROOT_TEXT_FILES
                and relative.as_posix() not in APPROVED_BINARY_ASSETS
                and not (not distribution_only and _is_ci_workflow_file(relative, path))
            ):
                errors.append(f"未获准分发的文件类型（临时产物或未经审核的资产）：{relative}")
            else:
                files.append(path)
        except OSError as exc:
            errors.append(f"无法检查源路径：{relative}：{exc}")

    candidates = (
        [root / name for name in RUNTIME_ENTRIES if (root / name).exists() or (root / name).is_symlink()]
        if distribution_only
        else [
            path for path in root.iterdir()
            if not is_local_directory(path.name) and path.name not in {".coverage", "htmlcov"}
        ]
    )
    for path in sorted(candidates):
        visit(path)
    return files, errors


def _is_safe_relative(value: str) -> bool:
    """包内相对路径。POSIX 上也按 Windows 规则拒绝盘符、驱动器相对路径、UNC 和反斜杠。"""
    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value:
        return False
    if value.startswith(("/", "\\")):
        return False
    windows = PureWindowsPath(value)
    if windows.drive or windows.root or windows.anchor or windows.is_absolute():
        return False
    parts = windows.parts
    if not parts or any(part in {"", ".", ".."} or ":" in part or "\\" in part for part in parts):
        return False
    posix = PurePosixPath(value)
    if posix.is_absolute() or not posix.parts or any(part in {"", ".", ".."} for part in posix.parts):
        return False
    return True


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _is_regular_file(path: Path) -> bool:
    try:
        return not path.is_symlink() and path.is_file()
    except OSError:
        return False


def _read_required_text(path: Path, label: str, errors: list[str]) -> str | None:
    if not _is_regular_file(path):
        errors.append(f"必需文件缺失或不是普通文件：{label}")
        return None
    try:
        raw = path.read_bytes()
    except OSError as exc:
        errors.append(f"无法读取必需文件：{label}：{exc}")
        return None
    if not raw:
        errors.append(f"必需文件为空：{label}")
        return None
    if raw.startswith(b"\xef\xbb\xbf"):
        errors.append(f"必需文件含 UTF-8 BOM：{label}")
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        errors.append(f"必需文件不是 UTF-8：{label}：{exc}")
        return None


def required_package_files(root: Path) -> list[str]:
    """完整性所需相对路径。法源分章来自该包的 source-index，不逐个写死。"""
    files = [
        ".codex-plugin/plugin.json",
        ".claude-plugin/plugin.json",
        "pyproject.toml",
        "scripts/run_python.py",
        "scripts/verify_package.py",
        "scripts/install_codex_skill.py",
        "模版.docx",
        "references/cn-legal-sources/source-index.json",
        *COMMON_RUNTIME_FILES,
        *OPTIONAL_REQUIRED_DATA_FILES,
    ]
    for relative in LEGAL_SOURCE_FILES.values():
        files.append(f"references/cn-legal-sources/{relative}")
    for skill in REQUIRED_SKILLS:
        files.append(f"skills/{skill}/SKILL.md")
        for name in REQUIRED_SKILL_SCRIPTS.get(skill, ()):
            files.append(f"skills/{skill}/scripts/{name}")
    for relative, _key, _expected in REQUIRED_CONTRACTS:
        files.append(relative)
    index = root / "references" / "cn-legal-sources" / "source-index.json"
    try:
        payload = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        payload = None
    topics = payload.get("topics") if isinstance(payload, dict) else None
    if isinstance(topics, dict):
        for rels in topics.values():
            if not isinstance(rels, list):
                continue
            for relative in rels:
                if isinstance(relative, str) and _is_safe_relative(relative):
                    files.append(f"references/cn-legal-sources/{relative}")
    return _dedupe(files)


def _contained_legal_path(legal_root: Path, relative: str) -> Path | None:
    """逐段拼接。拒绝盘符片段，避免 Windows 上把 C:foo 当成新的路径根。不访问候选路径。"""
    if not _is_safe_relative(relative):
        return None
    candidate = legal_root
    for part in PurePosixPath(relative).parts:
        if part in {"", ".", ".."} or ":" in part or "\\" in part or "/" in part:
            return None
        candidate = candidate / part
    try:
        candidate.relative_to(legal_root)
    except ValueError:
        return None
    root_text = os.path.normpath(os.fspath(legal_root))
    cand_text = os.path.normpath(os.fspath(candidate))
    try:
        if os.path.commonpath([root_text, cand_text]) != root_text:
            return None
    except ValueError:
        return None
    return candidate


def _require_legal_file(legal_root: Path, relative: str, errors: list[str], seen: set[str]) -> None:
    if relative in seen:
        return
    seen.add(relative)
    path = _contained_legal_path(legal_root, relative)
    if path is None:
        errors.append(f"法源索引含非法路径：{relative!r}")
        return
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size <= 0:
            errors.append(f"法源缺失或为空：{relative}")
    except OSError as exc:
        errors.append(f"无法读取法源：{relative}：{exc}")


def _extract_pyproject_version(project_text: str) -> str | None:
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"\s*$', project_text)
    return match.group(1).strip() if match else None


def check_package_integrity(root: Path) -> list[str]:
    """与 pip/venv 无关的运行资源检查。缺失或空壳插件清单不能算完整包。"""
    errors: list[str] = []
    versions: dict[str, str] = {}
    plugin = _read_required_text(root / ".codex-plugin" / "plugin.json", ".codex-plugin/plugin.json", errors)
    if plugin is not None:
        try:
            payload = json.loads(plugin)
        except json.JSONDecodeError as exc:
            errors.append(f"插件清单不是 JSON：.codex-plugin/plugin.json：{exc}")
        else:
            if not isinstance(payload, dict):
                errors.append("插件清单顶层必须是 JSON 对象：.codex-plugin/plugin.json")
            else:
                if payload.get("name") != PLUGIN_NAME:
                    errors.append(f"插件清单 name 必须是 {PLUGIN_NAME}")
                skills = payload.get("skills")
                if not isinstance(skills, str) or not skills.strip():
                    errors.append("插件清单缺少有效 skills 路径")
                version = payload.get("version")
                if not isinstance(version, str) or not version.strip():
                    errors.append("插件清单缺少有效 version")
                else:
                    versions[".codex-plugin/plugin.json"] = version.strip()
    claude_plugin_path = root / ".claude-plugin" / "plugin.json"
    if claude_plugin_path.exists() or claude_plugin_path.is_symlink():
        claude_plugin = _read_required_text(claude_plugin_path, ".claude-plugin/plugin.json", errors)
        if claude_plugin is not None:
            try:
                cpayload = json.loads(claude_plugin)
            except json.JSONDecodeError as exc:
                errors.append(f"插件清单不是 JSON：.claude-plugin/plugin.json：{exc}")
            else:
                if isinstance(cpayload, dict) and isinstance(cpayload.get("version"), str) and cpayload["version"].strip():
                    versions[".claude-plugin/plugin.json"] = cpayload["version"].strip()
                else:
                    errors.append("插件清单缺少有效 version：.claude-plugin/plugin.json")
    project = _read_required_text(root / "pyproject.toml", "pyproject.toml", errors)
    if project is not None:
        if 'name = "cn-patent-agent-skills"' not in project:
            errors.append("pyproject.toml 不是本包项目文件")
        py_ver = _extract_pyproject_version(project)
        if py_ver:
            versions["pyproject.toml"] = py_ver
    if len(set(versions.values())) > 1:
        detail = "，".join(f"{k}={v}" for k, v in sorted(versions.items()))
        errors.append(f"包版本号不一致：{detail}")
    runner = _read_required_text(root / "scripts" / "run_python.py", "scripts/run_python.py", errors)
    if runner is not None and "def main" not in runner:
        errors.append("运行入口 scripts/run_python.py 不是有效 runner")
    verifier = _read_required_text(root / "scripts" / "verify_package.py", "scripts/verify_package.py", errors)
    if verifier is not None and "def verify_tree" not in verifier:
        errors.append("scripts/verify_package.py 不是包完整性验证器")
    installer = _read_required_text(
        root / "scripts" / "install_codex_skill.py", "scripts/install_codex_skill.py", errors)
    if installer is not None and "def check_package_integrity" not in installer:
        errors.append("scripts/install_codex_skill.py 缺少共享完整性检查")
    for rel in (*COMMON_RUNTIME_FILES, *OPTIONAL_REQUIRED_DATA_FILES):
        _read_required_text(root / rel, rel, errors)
    template = root / "模版.docx"
    if template.is_symlink() or not template.is_file():
        errors.append("默认模板缺失：模版.docx")
    else:
        try:
            with template.open("rb") as handle:
                magic = handle.read(4)
            if template.stat().st_size <= 0 or magic != b"PK\x03\x04":
                errors.append("默认模板不是有效 DOCX：模版.docx")
        except OSError as exc:
            errors.append(f"无法读取默认模板：模版.docx：{exc}")
    for skill in REQUIRED_SKILLS:
        label = f"skills/{skill}/SKILL.md"
        text = _read_required_text(root / "skills" / skill / "SKILL.md", label, errors)
        if text is not None and not text.strip():
            errors.append(f"必需文件为空：{label}")
        scripts = REQUIRED_SKILL_SCRIPTS.get(skill)
        if not scripts:
            errors.append(f"安装器未声明 Skill 的真实脚本：{skill}")
            continue
        for name in scripts:
            script_label = f"skills/{skill}/scripts/{name}"
            script_text = _read_required_text(root / script_label, script_label, errors)
            if script_text is not None and not script_text.strip():
                errors.append(f"必需文件为空：{script_label}")
    for relative, key, expected in REQUIRED_CONTRACTS:
        text = _read_required_text(root / relative, relative, errors)
        if text is None:
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            errors.append(f"必要合同不是 JSON：{relative}：{exc}")
            continue
        ident = payload.get(key) if isinstance(payload, dict) else None
        if ident != expected:
            errors.append(f"必要合同标识不符：{relative} 需要 {key}={expected}")
    legal = root / "references" / "cn-legal-sources"
    index_label = "references/cn-legal-sources/source-index.json"
    index_text = _read_required_text(legal / "source-index.json", index_label, errors)
    seen: set[str] = set()
    if index_text is not None:
        try:
            payload = json.loads(index_text)
        except json.JSONDecodeError as exc:
            errors.append(f"法源索引无法读取或不是 JSON：source-index.json：{exc}")
            payload = None
        if not isinstance(payload, dict) or payload.get("schema_id") != LEGAL_INDEX_SCHEMA:
            errors.append(f"法源索引无效：schema_id 不是 {LEGAL_INDEX_SCHEMA}")
        else:
            policy = payload.get("policy")
            if not isinstance(policy, dict) or policy.get("default") != "load_topic_files_only":
                errors.append("法源索引无效：policy.default 不是 load_topic_files_only")
            sources = payload.get("sources")
            if not isinstance(sources, dict):
                errors.append("法源索引无效：缺少 sources")
                sources = {}
            for key, relative in LEGAL_SOURCE_FILES.items():
                if sources.get(key) != relative:
                    errors.append(f"法源索引未声明必要文件：{key} -> {relative}")
                if _is_safe_relative(relative):
                    _require_legal_file(legal, relative, errors, seen)
            topics = payload.get("topics")
            if not isinstance(topics, dict) or not topics:
                errors.append("法源索引无效：缺少 topics")
            else:
                for topic, rels in topics.items():
                    if not isinstance(rels, list) or not rels:
                        errors.append(f"法源主题无效：{topic}")
                        continue
                    for relative in rels:
                        if not isinstance(relative, str) or not _is_safe_relative(relative):
                            rendered = repr(relative) if isinstance(relative, str) else type(relative).__name__
                            errors.append(f"法源索引含非法路径：{topic}：{rendered}")
                            continue
                        _require_legal_file(legal, relative, errors, seen)
    return errors
