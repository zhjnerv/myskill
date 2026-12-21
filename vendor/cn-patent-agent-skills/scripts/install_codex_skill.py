#!/usr/bin/env python3
"""把本仓库以 Codex 文件系统 Skill 集合一键安装到用户目录。"""
from __future__ import annotations

import argparse
import json
import os
import importlib.util
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
from cn_patent_common import package_policy as _policy  # noqa: E402

PLUGIN_NAME = _policy.PLUGIN_NAME
REQUIRED_SKILLS = _policy.REQUIRED_SKILLS
RUNTIME_ENTRIES = _policy.RUNTIME_ENTRIES
SOURCE_SUFFIXES = _policy.SOURCE_SUFFIXES
ROOT_TEXT_FILES = _policy.ROOT_TEXT_FILES
APPROVED_BINARY_ASSETS = _policy.APPROVED_BINARY_ASSETS
CACHE_DIRS = _policy.CACHE_DIRS
LOCAL_DIRS = _policy.LOCAL_DIRS
# 依赖取消要给进程一点时间消化 SIGTERM；测试可调低。SIGTERM 被忽略时再 SIGKILL。
DEPENDENCY_CANCEL_GRACE_SECONDS = 2.0
# Windows 没有 SIGKILL；那里 terminate() 本身就是强制终止，升级信号只作占位。
FORCE_KILL_SIGNAL = getattr(signal, "SIGKILL", signal.SIGTERM)
MANUAL_RESTORE_REQUIRED = "必须人工确认后才能恢复"
DEPENDENCY_BLOCK_KEY = "dependency_processes"
LEGAL_INDEX_SCHEMA = _policy.LEGAL_INDEX_SCHEMA
LEGAL_SOURCE_FILES = _policy.LEGAL_SOURCE_FILES
REQUIRED_SKILL_SCRIPTS = _policy.REQUIRED_SKILL_SCRIPTS
REQUIRED_CONTRACTS = _policy.REQUIRED_CONTRACTS

is_local_directory = _policy.is_local_directory
collect_source_files = _policy.collect_source_files
_is_safe_relative = _policy._is_safe_relative
_dedupe = _policy._dedupe
_is_regular_file = _policy._is_regular_file
_read_required_text = _policy._read_required_text
_contained_legal_path = _policy._contained_legal_path
_require_legal_file = _policy._require_legal_file
required_package_files = _policy.required_package_files


def check_package_integrity(root: Path) -> list[str]:
    """与 pip/venv 无关的运行资源检查，委托共享分发策略。"""
    return _policy.check_package_integrity(root)


TRANSACTION_NAME = f".{PLUGIN_NAME}.transaction.json"
BACKUP_NAME = f".{PLUGIN_NAME}.backup"
ENTRY_BACKUP_NAME = f".{PLUGIN_NAME}.entries.backup"
_SIGNAL_CONTEXT: tuple[Path, Path] | None = None


def default_codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()


def copy_runtime(source: Path, staging: Path) -> None:
    files, errors = collect_source_files(source, distribution_only=True)
    if errors:
        raise RuntimeError("源包不满足分发边界：\n" + "\n".join(f"- {e}" for e in errors))
    staging.mkdir(parents=True, exist_ok=False)
    for path in files:
        relative = path.relative_to(source)
        target = staging / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


_VERIFY_MODULE: Any = None
_TRACKED_DEPENDENCY_PROCESSES: list[dict[str, Any]] = []


def _load_verify_module() -> Any:
    """加载与本安装器同目录的验证器。

    完整性规则以正在执行的安装器为准。不执行候选包里的 verify_package.py，
    避免候选删除必需 Skill 后仍给自己签发 PASS。
    """
    global _VERIFY_MODULE
    if _VERIFY_MODULE is not None:
        return _VERIFY_MODULE
    path = Path(__file__).resolve().with_name("verify_package.py")
    spec = importlib.util.spec_from_file_location("cn_codex_verify_package_for_install", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载完整性验证器：{path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _VERIFY_MODULE = module
    return module


def _verify_staged_tree(root: Path) -> list[str]:
    errors = _load_verify_module().verify_tree(root)
    if not isinstance(errors, list) or any(not isinstance(item, str) for item in errors):
        raise RuntimeError("完整性验证器返回了无法理解的结果")
    return errors


def _register_dependency_process(process: subprocess.Popen[Any], *, group: bool) -> dict[str, Any]:
    record: dict[str, Any] = {
        "process": process,
        "group": bool(group) and os.name == "posix",
        "pgid": None,
        "leader_pid": process.pid,
        "leader_starttime": None,
        "group_proven": False,
    }
    if record["group"]:
        _capture_group_proof(record)
    _TRACKED_DEPENDENCY_PROCESSES.append(record)
    return record


def _discard_dependency_process(record: dict[str, Any]) -> None:
    try:
        _TRACKED_DEPENDENCY_PROCESSES.remove(record)
    except ValueError:
        pass


def _pid_exists(pid: int) -> bool:
    if pid <= 1 or pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _proc_stat(pid: int) -> tuple[str, int, int] | None:
    """返回 (state, pgrp, starttime)。comm 可能含空格和括号，所以从最后一个 ')' 后面拆。"""
    if pid <= 0:
        return None
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    marker = raw.rfind(")")
    if marker < 0 or marker + 2 >= len(raw):
        return None
    fields = raw[marker + 2:].split()
    # 去掉 pid 和 comm 后，state/pgrp/starttime 分别是第 3、5、22 字段。
    if len(fields) < 20:
        return None
    try:
        return fields[0], int(fields[2]), int(fields[19])
    except ValueError:
        return None


def _iter_proc_pids() -> list[int]:
    try:
        names = os.listdir("/proc")
    except OSError:
        return []
    pids: list[int] = []
    for name in names:
        if name.isdigit():
            pids.append(int(name))
    return pids


def _capture_group_proof(record: dict[str, Any]) -> None:
    """在回收父进程之前记下进程组身份。之后父进程退出也不能再向 getpgid 要这个身份。"""
    pid = record["process"].pid
    try:
        pgid = os.getpgid(pid)
    except ProcessLookupError:
        record["group_refused"] = True
        return
    stat = _proc_stat(pid)
    start = None if stat is None else stat[2]
    own = os.getpgrp()
    proven = (
        isinstance(pgid, int) and pgid > 1 and pgid == pid and pgid != own
        and isinstance(start, int) and Path("/proc").is_dir()
    )
    record["pgid"] = pgid if isinstance(pgid, int) else None
    record["leader_pid"] = pid
    record["leader_starttime"] = start
    record["group_proven"] = proven
    if not proven:
        record["group_refused"] = True


def _group_id_reused(record: dict[str, Any]) -> bool:
    """leader pid 已换成另一段生命，并且它正占着我们保存的进程组号时，killpg 会打到别人。"""
    stat = _proc_stat(record.get("leader_pid"))
    if stat is None:
        return False
    _state, pgrp, starttime = stat
    saved = record.get("leader_starttime")
    if not isinstance(saved, int) or starttime == saved:
        return False
    return pgrp == record.get("pgid")


def _proven_group_members(record: dict[str, Any]) -> tuple[str, list[int]]:
    """返回 ('empty'|'live'|'unproven', 非僵尸成员)。

    父进程退出后 /proc 父树会消失，同组子孙仍可能活着。只认启动时证明过的进程组号。
    """
    if record.get("group_unproven") or not record.get("group_proven"):
        return "unproven", []
    if os.name != "posix" or not Path("/proc").is_dir():
        return "unproven", []
    if _group_id_reused(record):
        record["group_unproven"] = True
        return "unproven", []
    pgid = record.get("pgid")
    if not isinstance(pgid, int) or pgid <= 1 or pgid == os.getpgrp():
        record["group_refused"] = True
        record["group_unproven"] = True
        return "unproven", []
    live: list[int] = []
    for pid in _iter_proc_pids():
        if pid <= 1 or pid == os.getpid():
            continue
        stat = _proc_stat(pid)
        if stat is None:
            continue
        state, pgrp, starttime = stat
        if pgrp != pgid or state == "Z":
            continue
        if pgrp == os.getpgrp():
            record["group_refused"] = True
            record["group_unproven"] = True
            return "unproven", []
        if pid == record.get("leader_pid") and starttime != record.get("leader_starttime"):
            record["group_unproven"] = True
            return "unproven", []
        live.append(pid)
    return ("live", live) if live else ("empty", [])


def _posix_descendants(pid: int) -> list[int]:
    if os.name != "posix" or not Path("/proc").is_dir():
        return []
    seen = {pid, os.getpid()}
    found: list[int] = []
    stack = [pid]
    while stack:
        current = stack.pop()
        try:
            text = Path(f"/proc/{current}/task/{current}/children").read_text(encoding="utf-8")
        except OSError:
            continue
        for part in text.split():
            try:
                child = int(part)
            except ValueError:
                continue
            if child in seen or child <= 1:
                continue
            seen.add(child)
            found.append(child)
            stack.append(child)
    return found


def _pinned_in_group(pid: int, pgid: int) -> bool:
    stat = _proc_stat(pid)
    if stat is None:
        return False
    state, pgrp, _start = stat
    return state != "Z" and pgrp == pgid


def _signal_proven_group(record: dict[str, Any], sig: int) -> str:
    status, members = _proven_group_members(record)
    if status != "live":
        return status
    opener = getattr(os, "pidfd_open", None)
    sender = getattr(signal, "pidfd_send_signal", None)
    pins: list[tuple[int, int]] = []
    try:
        if opener is not None:
            for pid in members:
                try:
                    pins.append((pid, opener(pid)))
                except OSError:
                    continue
        if _group_id_reused(record):
            record["group_unproven"] = True
            return "unproven"
        pgid = record.get("pgid")
        if not isinstance(pgid, int) or pgid <= 1 or pgid == os.getpgrp():
            record["group_refused"] = True
            record["group_unproven"] = True
            return "unproven"
        pinned_live = [(pid, fd) for pid, fd in pins if _pinned_in_group(pid, pgid)]
        observed, _members = _proven_group_members(record)
        if observed == "unproven":
            return "unproven"
        # 钉住的活进程还在本组里时，组号不能被复用。没有 pidfd 时，两次扫描都看到活进程才发组信号。
        if not pinned_live and observed != "live":
            return observed
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            pass
        except PermissionError:
            record["group_unproven"] = True
            return "unproven"
        if sender is not None:
            for _pid, fd in pinned_live:
                try:
                    sender(fd, sig)
                except OSError:
                    pass
        return "live"
    finally:
        for _pid, fd in pins:
            try:
                os.close(fd)
            except OSError:
                pass


def _signal_direct(record: dict[str, Any], sig: int, *, force: bool = False) -> None:
    """force 表示升级到强制终止。Windows 没有 SIGKILL 号，terminate() 本身就是强制终止。"""
    process: subprocess.Popen[Any] = record["process"]
    if process.poll() is not None:
        return
    try:
        hard = force or (hasattr(signal, "SIGKILL") and sig == signal.SIGKILL)
        if hard:
            process.kill()
        else:
            process.terminate()
    except OSError:
        pass


def _capture_descendant_identities(record: dict[str, Any]) -> None:
    """在任何终止信号前记录子孙身份，父进程退出后仍可核对已脱组的成员。"""
    process = record["process"]
    if process.poll() is not None:
        return
    identities = record.setdefault("descendant_identities", {})
    for pid in _posix_descendants(process.pid):
        stat = _proc_stat(pid)
        if stat is not None and stat[0] != "Z":
            identities[pid] = stat[2]


def _signal_known_descendants(record: dict[str, Any], sig: int) -> None:
    opener = getattr(os, "pidfd_open", None)
    sender = getattr(signal, "pidfd_send_signal", None)
    for pid, starttime in record.get("descendant_identities", {}).items():
        stat = _proc_stat(pid)
        if stat is None or stat[0] == "Z" or stat[2] != starttime:
            continue
        if opener is None or sender is None:
            record["descendants_unproven"] = True
            continue
        fd = None
        try:
            fd = opener(pid)
            pinned = _proc_stat(pid)
            if pinned is not None and pinned[2] == starttime:
                sender(fd, sig)
        except ProcessLookupError:
            pass
        except OSError:
            record["descendants_unproven"] = True
        finally:
            if fd is not None:
                os.close(fd)


def _signal_dependency_tree(record: dict[str, Any], sig: int, *, force: bool = False) -> str:
    """向本次任务证明过的进程组和已观察子孙发信号，不先销毁父树。"""
    if os.name != "posix" or not record.get("group_proven") or record.get("group_unproven"):
        _signal_direct(record, sig, force=force)
        return "direct-only"
    _capture_descendant_identities(record)
    _signal_known_descendants(record, sig)
    outcome = _signal_proven_group(record, sig)
    if outcome == "unproven":
        _signal_direct(record, sig, force=force)
        return "direct-only"
    _signal_direct(record, sig, force=force)
    return "process-group"


def _reap_direct(process: subprocess.Popen[Any], timeout: float) -> bool:
    if process.poll() is not None:
        return True
    if os.name != "posix":
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return False
        return True
    deadline = time.monotonic() + timeout
    while True:
        try:
            got, status = os.waitpid(process.pid, os.WNOHANG)
        except ChildProcessError:
            if process.poll() is None:
                process.returncode = -1
            return True
        if got == process.pid:
            if os.WIFSIGNALED(status):
                process.returncode = -os.WTERMSIG(status)
            elif os.WIFEXITED(status):
                process.returncode = os.WEXITSTATUS(status)
            else:
                process.returncode = status
            return True
        if time.monotonic() >= deadline:
            return process.poll() is not None
        time.sleep(0.02)


def _groups_are_clear(records: list[dict[str, Any]]) -> tuple[bool, list[int]]:
    """身份都证明了且没有活进程时返回 (True, [])。无法证明时第一个值是 False。"""
    live: list[int] = []
    clear = True
    for record in records:
        for pid, starttime in record.get("descendant_identities", {}).items():
            stat = _proc_stat(pid)
            if stat is not None and stat[0] != "Z" and stat[2] == starttime:
                clear = False
                live.append(pid)
        if record.get("descendants_unproven"):
            clear = False
        if (
            os.name != "posix"
            or not record.get("group_proven")
            or record.get("group_unproven")
            or record.get("group_refused")
        ):
            clear = False
            continue
        status, members = _proven_group_members(record)
        if status != "empty":
            clear = False
            live.extend(members)
    return clear, live


def _wait_groups_clear(records: list[dict[str, Any]], timeout: float) -> tuple[bool, list[int]]:
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        clear, live = _groups_are_clear(records)
        if clear or not live or time.monotonic() >= deadline:
            return clear, live
        time.sleep(0.02)


def _cancel_report(
    tracked: int, direct_stopped: bool, remaining: int, safe: bool, mechanism: str,
    claims: bool, proven: bool, limitation: str,
) -> dict[str, Any]:
    return {
        "tracked": tracked,
        "direct_stopped": direct_stopped,
        "remaining_descendants": remaining,
        "safe_to_restore": safe,
        "mechanism": mechanism,
        "claims_full_process_tree": claims,
        "descendants_proven": proven,
        "limitation": limitation,
    }


def _cancel_tracked_dependency_processes() -> dict[str, Any]:
    """取消已跟踪的依赖进程。只有证明进程组里没有活进程时才允许恢复旧目录。"""
    records = list(_TRACKED_DEPENDENCY_PROCESSES)
    grace = max(0.0, float(DEPENDENCY_CANCEL_GRACE_SECONDS))
    if not records:
        return _cancel_report(0, True, 0, True, "none", False, True, "")
    if os.name != "posix":
        # 不在这里实现未经本环境验证的 Windows Job Object。直接子进程结束不能证明子孙已退出。
        for record in records:
            _signal_direct(record, signal.SIGTERM)
        direct_stopped = all(_reap_direct(record["process"], grace) for record in records)
        if not direct_stopped:
            for record in records:
                _signal_direct(record, FORCE_KILL_SIGNAL, force=True)
            direct_stopped = all(_reap_direct(record["process"], grace) for record in records)
        limitation = (
            "非 POSIX 平台只能结束安装器直接持有的依赖进程，不宣称其子进程树已终止；"
            f"不能安全恢复旧目录，{MANUAL_RESTORE_REQUIRED}"
        )
        return _cancel_report(
            len(records), direct_stopped, -1, False, "direct-only", False, False, limitation,
        )
    mechanism = "process-group"
    for record in records:
        if _signal_dependency_tree(record, signal.SIGTERM) != "process-group":
            mechanism = "direct-only"
    direct_stopped = all(_reap_direct(record["process"], grace) for record in records)
    clear, live = _groups_are_clear(records)
    if (not direct_stopped) or (not clear):
        for record in records:
            if _signal_dependency_tree(record, FORCE_KILL_SIGNAL, force=True) != "process-group":
                mechanism = "direct-only"
        direct_stopped = all(_reap_direct(record["process"], grace) for record in records)
        clear, live = _wait_groups_clear(records, grace)
    group_refused = any(record.get("group_refused") for record in records)
    group_unproven = any(record.get("group_unproven") for record in records)
    enumerated = Path("/proc").is_dir()
    proven = bool(clear and not live and not group_refused and not group_unproven)
    claims = bool(
        mechanism == "process-group" and enumerated and direct_stopped and proven
    )
    safe = bool(direct_stopped and proven)
    if safe:
        for record in records:
            _discard_dependency_process(record)
    if group_unproven:
        limitation = (
            "未能证明依赖进程组仍属于本次安装任务，已拒绝 killpg，避免 PID 复用后误杀其他进程；"
            f"已保留事务现场，{MANUAL_RESTORE_REQUIRED}"
        )
    elif not enumerated:
        limitation = f"当前系统不能枚举依赖进程组，不宣称整个进程树已终止；{MANUAL_RESTORE_REQUIRED}"
    elif group_refused or mechanism == "direct-only" or not clear:
        limitation = (
            "依赖进程组身份未证明或仍有成员存活，已拒绝把未知进程当成已结束；"
            f"{MANUAL_RESTORE_REQUIRED}"
        )
    elif not direct_stopped or live:
        limitation = f"仍有依赖进程未能确认退出，已保留事务现场，{MANUAL_RESTORE_REQUIRED}"
    elif claims:
        limitation = ""
    else:
        limitation = f"未能确认依赖进程树已终止，已保留事务现场，{MANUAL_RESTORE_REQUIRED}"
    return _cancel_report(
        len(records), direct_stopped, -1 if not proven else len(live), safe, mechanism,
        claims, proven, limitation,
    )


def _record_confirmed_clear(record: dict[str, Any]) -> bool:
    if not any(item is record for item in _TRACKED_DEPENDENCY_PROCESSES):
        return True
    clear, live = _groups_are_clear([record])
    return clear and not live


def _run_tracked_command(
    command: list[str], *, cwd: Path | None = None, stdout: Any = None,
) -> subprocess.CompletedProcess[Any]:
    """启动依赖命令并登记进程。POSIX 使用新会话，便于按进程组取消。"""
    popen_kwargs: dict[str, Any] = {"cwd": None if cwd is None else str(cwd), "stdout": stdout}
    group = os.name == "posix"
    if group:
        popen_kwargs["start_new_session"] = True
    elif os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        if creationflags:
            popen_kwargs["creationflags"] = creationflags
    process = subprocess.Popen(command, **popen_kwargs)
    record = _register_dependency_process(process, group=group)
    try:
        if not record.get("group_proven"):
            if os.name == "posix":
                reason = f"依赖进程组身份未能证明，不能确认子孙进程已终止；{MANUAL_RESTORE_REQUIRED}"
            else:
                reason = (
                    "非 POSIX 平台只能结束安装器直接持有的依赖进程，不宣称其子进程树已终止；"
                    f"{MANUAL_RESTORE_REQUIRED}"
                )
            _block_open_transaction_for_unprovable_dependency(reason)
        process.communicate()
    except BaseException:
        _cancel_tracked_dependency_processes()
        raise
    if record.get("group_proven") and not _record_confirmed_clear(record):
        report = _cancel_tracked_dependency_processes()
        if not report.get("safe_to_restore"):
            raise RuntimeError(
                str(report.get("limitation") or f"依赖进程组在直接进程退出后仍无法确认已终止；{MANUAL_RESTORE_REQUIRED}")
            )
    if process.poll() is not None and record.get("group_proven") and _record_confirmed_clear(record):
        _discard_dependency_process(record)
    if process.returncode != 0:
        raise subprocess.CalledProcessError(process.returncode, command)
    return subprocess.CompletedProcess(command, process.returncode)


def install_dependencies(runtime: Path, *, with_dev: bool) -> dict[str, Any]:
    venv = runtime / ".venv"
    try:
        _run_tracked_command([sys.executable, "-m", "venv", str(venv)])
    except subprocess.CalledProcessError as exc:
        raise RuntimeError("创建虚拟环境失败；Debian/Ubuntu 请先安装 python3-venv，然后重新运行安装器。") from exc
    python = venv_python(venv)
    _run_tracked_command([str(python), "-m", "pip", "install", "--upgrade", "pip"], stdout=sys.stderr)
    extras = "docx,dev" if with_dev else "docx"
    _run_tracked_command(
        [str(python), "-m", "pip", "install", f".[{extras}]"], cwd=runtime, stdout=sys.stderr)
    _run_tracked_command([str(python), "scripts/verify_package.py"], cwd=runtime, stdout=sys.stderr)
    return {"python": str(python), "extras": extras}


def remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


@contextmanager
def _installation_lock(vendor: Path):
    """OS 文件锁随进程死亡自动释放，避免两个安装器互相恢复尚在运行的事务。"""
    path = vendor / f".{PLUGIN_NAME}.lock"
    if path.is_symlink():
        raise RuntimeError(f"安装锁不能是符号链接：{path}")
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.write(b"0")
            handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError("另一个安装器正在运行，拒绝并发修改") from exc
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError("另一个安装器正在运行，拒绝并发修改") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            # POSIX close 也会释放 flock，无需维护容易过期的 PID 文件。


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    fd, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _tx_paths(vendor: Path, skills_home: Path) -> tuple[Path, Path, Path]:
    # 入口备份与入口同盘；不要求 skills 和 vendor 位于同一个挂载点。
    return vendor / TRANSACTION_NAME, vendor / BACKUP_NAME, skills_home / ENTRY_BACKUP_NAME


def _read_transaction(vendor: Path, skills_home: Path) -> dict[str, Any]:
    journal_path, _, entries_backup = _tx_paths(vendor, skills_home)
    if journal_path.is_symlink() or entries_backup.is_symlink():
        raise RuntimeError("事务日志/入口备份目录不能是符号链接；已保留现场")
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    if (journal.get("schema_id") != "cn-patent-codex-skill-install-transaction/v1"
            or journal.get("phase") not in {"prepared", "committed", "rolled_back"}
            or type(journal.get("runtime_existed")) is not bool
            or set(journal.get("entries_existed", {})) != set(REQUIRED_SKILLS)
            or any(type(value) is not bool for value in journal["entries_existed"].values())):
        raise RuntimeError(f"事务日志损坏或格式不受支持，已保留备份：{journal_path}")
    # 日志不携带可执行的目标绝对路径，恢复目标只由当前 codex_home 推导。
    staging_name = journal.get("staging_name", "")
    if (not isinstance(staging_name, str) or not staging_name.startswith(f".{PLUGIN_NAME}-")
            or Path(staging_name).name != staging_name or "/" in staging_name or "\\" in staging_name):
        raise RuntimeError("非法暂存目录，拒绝恢复并保留现场")
    return journal


def _cleanup_transaction(vendor: Path, skills_home: Path, journal: dict[str, Any]) -> None:
    journal_path, runtime_backup, entries_backup = _tx_paths(vendor, skills_home)
    remove_path(runtime_backup)
    remove_path(entries_backup)
    remove_path(vendor / journal["staging_name"])
    # 日志最后删除：清理失败/被强制终止后，启动时依 phase 继续，不回滚已提交状态。
    journal_path.unlink()


def _mutate_prepared_journal(vendor: Path, skills_home: Path, mutate: Any) -> None:
    journal_path = vendor / TRANSACTION_NAME
    if not _exists(journal_path):
        return
    journal = _read_transaction(vendor, skills_home)
    if journal.get("phase") != "prepared":
        return
    if mutate(journal):
        _atomic_json(journal_path, journal)


def _mark_cancelling(vendor: Path, skills_home: Path, reason: str) -> None:
    def mutate(journal: dict[str, Any]) -> bool:
        current = journal.get(DEPENDENCY_BLOCK_KEY)
        # 非 POSIX 或身份无法证明时写下的硬阻塞，不能被一次“正在取消”覆盖掉。
        if isinstance(current, dict) and current.get("state") == "unconfirmed":
            return False
        journal[DEPENDENCY_BLOCK_KEY] = {
            "state": "cancelling",
            "manual_confirmation_required": True,
            "reason": reason,
        }
        return True

    _mutate_prepared_journal(vendor, skills_home, mutate)


def _mark_unconfirmed(vendor: Path, skills_home: Path, reason: str) -> None:
    def mutate(journal: dict[str, Any]) -> bool:
        journal[DEPENDENCY_BLOCK_KEY] = {
            "state": "unconfirmed",
            "manual_confirmation_required": True,
            "reason": reason,
        }
        return True

    _mutate_prepared_journal(vendor, skills_home, mutate)


def _clear_provisional_dependency_block(vendor: Path, skills_home: Path) -> None:
    def mutate(journal: dict[str, Any]) -> bool:
        current = journal.get(DEPENDENCY_BLOCK_KEY)
        if not isinstance(current, dict) or current.get("state") != "cancelling":
            return False
        journal.pop(DEPENDENCY_BLOCK_KEY, None)
        return True

    _mutate_prepared_journal(vendor, skills_home, mutate)


def _dependency_restore_block_reason(journal: dict[str, Any]) -> str | None:
    if DEPENDENCY_BLOCK_KEY not in journal:
        return None
    block = journal[DEPENDENCY_BLOCK_KEY]
    if not isinstance(block, dict):
        return "dependency_processes 字段损坏"
    state = block.get("state")
    manual = block.get("manual_confirmation_required")
    if state == "operator-confirmed" and manual is False:
        return None
    if state == "cancelling":
        return "依赖进程取消未完成"
    if state == "unconfirmed" and manual is True:
        reason = block.get("reason")
        if isinstance(reason, str) and reason:
            return reason
        return "依赖进程树未确认终止"
    return "dependency_processes 状态无法识别，拒绝自动恢复"


def _block_open_transaction_for_unprovable_dependency(reason: str) -> None:
    context = _SIGNAL_CONTEXT
    if context is None:
        return
    vendor, skills_home = context
    _mark_unconfirmed(vendor, skills_home, reason)


def _finish_cancelled_transaction(vendor: Path, skills_home: Path) -> dict[str, Any]:
    journal_path = vendor / TRANSACTION_NAME
    if _exists(journal_path) and _TRACKED_DEPENDENCY_PROCESSES:
        _mark_cancelling(vendor, skills_home, "依赖进程取消尚未完成")
    report = _cancel_tracked_dependency_processes()
    if not _exists(journal_path):
        return report
    if report.get("safe_to_restore") and report.get("descendants_proven"):
        _clear_provisional_dependency_block(vendor, skills_home)
    elif report.get("tracked"):
        _mark_unconfirmed(
            vendor, skills_home, str(report.get("limitation") or "未能确认依赖进程树已终止"),
        )
    try:
        journal = _read_transaction(vendor, skills_home)
    except RuntimeError as exc:
        blocked = dict(report)
        blocked["safe_to_restore"] = False
        blocked["limitation"] = str(exc)
        return blocked
    if journal.get("phase") == "prepared":
        reason = _dependency_restore_block_reason(journal)
        if reason:
            blocked = dict(report)
            blocked["safe_to_restore"] = False
            if not blocked.get("limitation"):
                blocked["limitation"] = reason
            return blocked
    return report


def _abort_installation(vendor: Path, skills_home: Path, exc: BaseException) -> None:
    """依赖树未确认结束时保留事务现场。调用方在成功恢复后仍抛出原来的安装错误。"""
    journal_path = vendor / TRANSACTION_NAME
    report = _finish_cancelled_transaction(vendor, skills_home)
    if not _exists(journal_path):
        return
    if report.get("safe_to_restore"):
        try:
            _restore_transaction(vendor, skills_home)
        except BaseException as recovery_error:
            raise RuntimeError(
                f"安装失败（{exc!r}），自动恢复未完成；备份/日志已保留，"
                f"下次启动将重试：{journal_path}；恢复错误：{recovery_error}"
            ) from exc
        return
    detail = str(report.get("limitation") or "依赖进程树未能确认已终止")
    raise RuntimeError(
        f"安装失败（{exc!r}），{detail}；已保留事务现场，{MANUAL_RESTORE_REQUIRED}：{journal_path}"
    ) from exc



def _restore_transaction(vendor: Path, skills_home: Path) -> None:
    """八个目标使用同一预写日志；恢复可重复执行，绝不删除唯一旧备份。"""
    journal_path, runtime_backup, entries_backup = _tx_paths(vendor, skills_home)
    journal = _read_transaction(vendor, skills_home)
    if journal["phase"] != "prepared":
        _cleanup_transaction(vendor, skills_home, journal)
        return
    blocked = _dependency_restore_block_reason(journal)
    if blocked is not None:
        raise RuntimeError(
            f"依赖进程树未能确认已终止，已保留事务现场和备份，{MANUAL_RESTORE_REQUIRED}。"
            f"确认没有本安装任务启动的进程仍在写入后，将事务日志 {DEPENDENCY_BLOCK_KEY}.state "
            "改为 operator-confirmed，且 manual_confirmation_required 设为 false，再重新运行安装器。"
            f"原因：{blocked}。日志：{journal_path}"
        )
    targets = [(vendor / PLUGIN_NAME, runtime_backup, journal["runtime_existed"])]
    targets += [(skills_home / name, entries_backup / name, journal["entries_existed"][name])
                for name in REQUIRED_SKILLS]
    for target, backup, existed in targets:
        if _exists(backup):
            remove_path(target)
            backup.replace(target)
        elif not existed:
            remove_path(target)
        elif not _exists(target):
            raise RuntimeError(f"旧目标及其备份均缺失，停止恢复并保留剩余备份：{target}")
        # 原有目标存在且备份不存在：它尚未移动，或上次恢复已归位。不能再删除。
    journal["phase"] = "rolled_back"
    _atomic_json(journal_path, journal)
    _cleanup_transaction(vendor, skills_home, journal)


def recover_pending(vendor: Path, skills_home: Path) -> None:
    """启动时恢复 SIGKILL 等留下的未提交事务；失败保留现场并阻止新安装。"""
    journal_path, runtime_backup, entries_backup = _tx_paths(vendor, skills_home)
    if _exists(journal_path):
        print(f"恢复/收尾上次安装事务：{journal_path}", file=sys.stderr)
        _restore_transaction(vendor, skills_home)
        return
    if _exists(entries_backup):
        raise RuntimeError(f"发现无日志的入口备份，拒绝覆盖：{entries_backup}")
    if _exists(runtime_backup):
        runtime = vendor / PLUGIN_NAME
        if _exists(runtime):
            raise RuntimeError(f"运行时与无日志旧备份同时存在，拒绝猜测或删除：{runtime_backup}")
        # 兼容旧安装器留下的重命名间隙备份，原子归位而不是删掉它。
        runtime_backup.replace(runtime)
        print(f"已恢复旧安装器的运行时备份：{runtime}", file=sys.stderr)


def _sigterm_handler(signum: int, frame: Any) -> None:
    """先取消依赖进程并等待已证明的进程组结束，再恢复旧版本；强杀由下次启动处理。

    Windows 的 terminate() 不可捕获，但 Ctrl+Break 会走这里，用户中断后仍应清掉事务现场。
    """
    signal.signal(signum, signal.SIG_IGN)
    context = _SIGNAL_CONTEXT
    if context is not None:
        vendor, skills_home = context
        try:
            report = _finish_cancelled_transaction(vendor, skills_home)
            journal_path = vendor / TRANSACTION_NAME
            if _exists(journal_path) and report.get("safe_to_restore"):
                _restore_transaction(vendor, skills_home)
            elif _exists(journal_path):
                print(
                    f"依赖进程树未能确认已终止，已保留事务现场，{MANUAL_RESTORE_REQUIRED}",
                    file=sys.stderr,
                )
            limitation = str(report.get("limitation") or "")
            if report.get("tracked") and limitation:
                print(limitation, file=sys.stderr)
        except BaseException as exc:
            print(f"取消依赖进程或自动恢复失败，保留事务现场：{exc}", file=sys.stderr)
    if os.name == "nt":
        # Windows 的 os.kill 无法重新投递 Ctrl+Break；以中断码退出，保留「被中断」语义。
        raise SystemExit(128 + int(signum))
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


def install_skill_links(runtime: Path, skills_home: Path, *, force: bool) -> list[dict[str, str]]:
    skills_home.mkdir(parents=True, exist_ok=True)
    installed: list[dict[str, str]] = []
    for name in REQUIRED_SKILLS:
        source = runtime / "skills" / name
        if not (source / "SKILL.md").is_file():
            raise RuntimeError(f"运行时缺少 Skill：{name}")
        target = skills_home / name
        if target.exists() or target.is_symlink():
            if not force:
                raise RuntimeError(f"Codex Skill 已存在，使用 --force 才能替换：{target}")
            remove_path(target)
        mode = "symlink"
        try:
            target.symlink_to(source, target_is_directory=True)
        except OSError:
            shutil.copytree(source, target)
            mode = "copy"
        installed.append({"name": name, "path": str(target), "mode": mode})
    return installed


def write_manifest(
    runtime: Path,
    codex_home: Path,
    installed: list[dict[str, str]],
    deps: dict[str, Any] | None,
    *,
    target_name: str = "codex",
) -> Path:
    manifest = {
        "schema_id": "cn-patent-codex-skill-install/v1" if target_name == "codex" else "cn-patent-skill-install/v1",
        "target": target_name,
        "installed_at": datetime.now(timezone.utc).isoformat(),
        "runtime_root": str(runtime),
        "target_home": str(codex_home),
        "codex_home": str(codex_home),
        "entry_skill": "cn-patent-workflow",
        "skills": installed,
        "dependencies": deps,
        "invocation": "$cn-patent-workflow",
    }
    generic_path = runtime / "install-manifest.json"
    generic_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if target_name == "codex":
        path = runtime / "codex-install.json"
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return path
    return generic_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1], help="仓库根目录")
    parser.add_argument("--codex-home", type=Path, default=default_codex_home(), help="Codex 用户目录")
    parser.add_argument("--skip-deps", action="store_true", help="不创建运行时虚拟环境")
    parser.add_argument("--with-dev", action="store_true", help="同时安装 pytest 等开发依赖")
    parser.add_argument("--force", action="store_true", help="替换已有同名 Skill 和运行时")
    return parser.parse_args()


def _begin_transaction(vendor: Path, runtime: Path, skills_home: Path, staging: Path) -> dict[str, Any]:
    journal_path, runtime_backup, entries_backup = _tx_paths(vendor, skills_home)
    if any(_exists(path) for path in (journal_path, runtime_backup, entries_backup)):
        raise RuntimeError("发现已有事务/备份，拒绝覆盖")
    journal = {
        "schema_id": "cn-patent-codex-skill-install-transaction/v1",
        "phase": "prepared", "staging_name": staging.parent.name,
        "runtime_existed": _exists(runtime),
        "entries_existed": {name: _exists(skills_home / name) for name in REQUIRED_SKILLS},
    }
    # 所有原始存在状态先落盘，再执行任何 rename。不要用 rename 后更新的列表
    # 推断已移动目标，否则 SIGKILL 恰好落在两者之间仍会遗漏旧入口。
    _atomic_json(journal_path, journal)
    entries_backup.mkdir()
    for name in REQUIRED_SKILLS:
        if journal["entries_existed"][name]:
            (skills_home / name).replace(entries_backup / name)
    if journal["runtime_existed"]:
        runtime.replace(runtime_backup)
    return journal


def _install(
    args: argparse.Namespace,
    source: Path,
    codex_home: Path,
    *,
    target_name: str = "codex",
) -> dict[str, Any]:
    vendor = codex_home / "vendor"
    runtime = vendor / PLUGIN_NAME
    skills_home = codex_home / "skills"
    skills_home.mkdir(parents=True, exist_ok=True)
    # 即使本轮源目录已失效，也先恢复上次安装，不让源检查阻塞旧版本归位。
    recover_pending(vendor, skills_home)
    if not (source / ".codex-plugin" / "plugin.json").is_file() and not (source / ".claude-plugin" / "plugin.json").is_file():
        raise RuntimeError(f"不是有效项目根目录：{source}")
    for name in REQUIRED_SKILLS:
        if not (source / "skills" / name / "SKILL.md").is_file():
            raise RuntimeError(f"源仓库缺少 Skill：{name}")
    if not args.force:
        for target in [runtime, *(skills_home / name for name in REQUIRED_SKILLS)]:
            if _exists(target):
                raise RuntimeError(f"安装目标已存在，使用 --force 更新：{target}")

    with tempfile.TemporaryDirectory(prefix=f".{PLUGIN_NAME}-", dir=vendor) as temporary:
        staging = Path(temporary) / PLUGIN_NAME
        copy_runtime(source, staging)
        problems = _verify_staged_tree(staging)
        if problems:
            raise RuntimeError(
                "安装前完整性检查失败，旧安装未替换：\n"
                + "\n".join(f"- {item}" for item in problems)
            )
        journal_path = vendor / TRANSACTION_NAME
        try:
            journal = _begin_transaction(vendor, runtime, skills_home, staging)
            staging.replace(runtime)
            deps = None if args.skip_deps else install_dependencies(runtime, with_dev=args.with_dev)
            installed = install_skill_links(runtime, skills_home, force=args.force)
            manifest_path = write_manifest(runtime, codex_home, installed, deps, target_name=target_name)
            journal["phase"] = "committed"
            _atomic_json(journal_path, journal)
        except BaseException as exc:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            _abort_installation(vendor, skills_home, exc)
            raise
        _cleanup_transaction(vendor, skills_home, journal)
    return {
        "status": "PASS",
        "target": target_name,
        "runtime_root": str(runtime),
        "entry_skill": "cn-patent-workflow",
        "invocation": "$cn-patent-workflow",
        "manifest": str(manifest_path),
        "skills": installed,
        "restart_required": True,
    }


def run_install(
    source: Path,
    target_home: Path,
    *,
    target_name: str = "codex",
    skip_deps: bool = False,
    with_dev: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """通用的带锁与原子事务回滚安装入口，供 install_skills.py 与本脚本复用。"""
    global _SIGNAL_CONTEXT
    source_resolved = source.expanduser().resolve()
    home_resolved = target_home.expanduser().resolve()
    vendor = home_resolved / "vendor"
    vendor.mkdir(parents=True, exist_ok=True)
    args = argparse.Namespace(
        source=source_resolved,
        codex_home=home_resolved,
        skip_deps=skip_deps,
        with_dev=with_dev,
        force=force,
    )
    with _installation_lock(vendor):
        previous_handlers = [(signal.SIGTERM, signal.signal(signal.SIGTERM, _sigterm_handler))]
        # Windows 的 Ctrl+Break 是唯一可捕获的中断；terminate() 直接终止进程，交给下次启动恢复。
        if hasattr(signal, "SIGBREAK"):
            previous_handlers.append((signal.SIGBREAK, signal.signal(signal.SIGBREAK, _sigterm_handler)))
        _SIGNAL_CONTEXT = (vendor, home_resolved / "skills")
        try:
            return _install(args, source_resolved, home_resolved, target_name=target_name)
        finally:
            _SIGNAL_CONTEXT = None
            for signum, previous in previous_handlers:
                signal.signal(signum, previous)


def main() -> int:
    global _SIGNAL_CONTEXT
    args = parse_args()
    source = args.source.expanduser().resolve()
    codex_home = args.codex_home.expanduser().resolve()
    vendor = codex_home / "vendor"
    vendor.mkdir(parents=True, exist_ok=True)
    with _installation_lock(vendor):
        previous_handlers = [(signal.SIGTERM, signal.signal(signal.SIGTERM, _sigterm_handler))]
        # Windows 的 Ctrl+Break 是唯一可捕获的中断；terminate() 直接终止进程，交给下次启动恢复。
        if hasattr(signal, "SIGBREAK"):
            previous_handlers.append((signal.SIGBREAK, signal.signal(signal.SIGBREAK, _sigterm_handler)))
        _SIGNAL_CONTEXT = (vendor, codex_home / "skills")
        try:
            result = _install(args, source, codex_home, target_name="codex")
        finally:
            _SIGNAL_CONTEXT = None
            for signum, previous in previous_handlers:
                signal.signal(signum, previous)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
