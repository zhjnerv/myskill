"""共享的确定性 I/O、哈希、路径边界与特征显示名工具（仅使用标准库）。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

FEATURE_CODE_RE = re.compile(r"(?<![A-Za-z0-9_])F\d{3}(?![A-Za-z0-9_])")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def collection_digest(items: list[dict[str, Any]]) -> str:
    material = sorted((str(item["artifact_id"]), str(item["sha256"])) for item in items)
    return sha256_bytes(canonical_json(material))


def stable_id(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:20]
    return f"{prefix}-{digest}"


def read_utf8_no_bom(path: Path, label: str = "文件", *, error_cls: type[Exception] = ValueError) -> str:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise error_cls(f"无法读取{label}：{path}：{exc}") from exc
    if raw.startswith(b"\xef\xbb\xbf"):
        raise error_cls(f"{label}含 BOM，必须使用 UTF-8 无 BOM：{path}")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise error_cls(f"{label}不是有效 UTF-8：{path}：{exc}") from exc


def load_json_object(path: Path, label: str = "JSON 文件", *, error_cls: type[Exception] = ValueError) -> dict[str, Any]:
    text = read_utf8_no_bom(path, label, error_cls=error_cls)
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise error_cls(f"{label}不是有效 JSON：{path}：{exc}") from exc
    if not isinstance(value, dict):
        raise error_cls(f"{label}顶层必须是对象：{path}")
    return value


def resolve_under(
    base_dir: Path,
    raw_path: str,
    label: str = "路径",
    *,
    error_cls: type[Exception] = ValueError,
) -> Path:
    """将路径解析至 base_dir 之下；先规范化 base_dir，拒绝空路径与越界/符号链接逃逸。"""
    if not isinstance(raw_path, str) or not raw_path.strip() or "\x00" in raw_path:
        raise error_cls(f"{label}必须是非空路径字符串")
    base = base_dir.resolve()
    candidate = Path(raw_path)
    resolved = candidate.resolve() if candidate.is_absolute() else (base / candidate).resolve()
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise error_cls(f"{label}必须位于目录内：{raw_path}") from exc
    return resolved


def write_atomic(path: Path, payload: bytes) -> None:
    """原子写文件，避免中断留下半截产物。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def feature_display_name(feature: dict[str, Any] | None, fallback: str = "未命名区别特征") -> str:
    """返回面向人工阅读的区别特征名称，绝不暴露 F000 这类内部代码。"""
    if isinstance(feature, dict):
        for field, limit in (("name", 0), ("statement", 30)):
            raw = feature.get(field)
            if isinstance(raw, str) and raw.strip():
                text = raw.strip()
                if not FEATURE_CODE_RE.fullmatch(text):
                    return text if limit == 0 or len(text) <= limit else text[:limit].rstrip()
    return fallback
