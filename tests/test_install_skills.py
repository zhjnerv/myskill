"""通用多 Agent 安装器 install_skills.py 与 run_python.py 可控回退测试。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALL_SKILLS = ROOT / "scripts" / "install_skills.py"
RUN_PYTHON = ROOT / "scripts" / "run_python.py"
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cn_patent_common import package_policy  # noqa: E402


def _make_complete_source(source: Path) -> None:
    for rel in package_policy.required_package_files(ROOT):
        origin = ROOT / rel
        target = source / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(origin, target)


@pytest.mark.parametrize("target", ["claude", "agents", "custom"])
def test_install_skills_supports_multiple_hosts_and_force_update(tmp_path, target):
    source = tmp_path / "source"
    _make_complete_source(source)
    host_home = tmp_path / f"home-{target}"

    cmd = [
        sys.executable, str(INSTALL_SKILLS),
        "--target", target,
        "--home", str(host_home),
        "--source", str(source),
        "--skip-deps",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    payload = json.loads(res.stdout)
    assert payload["status"] == "PASS"
    assert payload["target"] == target
    runtime = host_home / "vendor" / package_policy.PLUGIN_NAME
    assert (runtime / "install-manifest.json").is_file()
    for name in package_policy.REQUIRED_SKILLS:
        assert (host_home / "skills" / name / "SKILL.md").is_file()

    # 不带 --force 重跑必须拒绝；带 --force 可正常更新
    dup = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert dup.returncode != 0
    upd = subprocess.run([*cmd, "--force"], capture_output=True, text=True, check=False)
    assert upd.returncode == 0, upd.stderr


def test_install_skills_custom_requires_home():
    res = subprocess.run(
        [sys.executable, str(INSTALL_SKILLS), "--target", "custom", "--skip-deps"],
        capture_output=True, text=True, check=False,
    )
    assert res.returncode != 0
    assert "--home" in res.stderr


def test_run_python_fail_closed_and_opt_in_stdlib_fallback(tmp_path):
    fake_root = tmp_path / "repo"
    scripts = fake_root / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy2(RUN_PYTHON, scripts / "run_python.py")
    stdlib_script = scripts / "hello_stdlib.py"
    stdlib_script.write_text("print('STDLIB_OK')\n", encoding="utf-8")
    outside = tmp_path / "outside.py"
    outside.write_text("print('NOPE')\n", encoding="utf-8")

    clean_env = {k: v for k, v in os.environ.items() if k != "CN_PATENT_ALLOW_SYSTEM_PYTHON"}

    # 默认无 .venv：fail-closed 返回 3
    blocked = subprocess.run(
        [sys.executable, str(scripts / "run_python.py"), str(stdlib_script)],
        env=clean_env, capture_output=True, text=True, check=False,
    )
    assert blocked.returncode == 3
    assert "CN_PATENT_ALLOW_SYSTEM_PYTHON" in blocked.stderr

    # 显式开启环境变量：标准库脚本可执行
    env_ok = {**clean_env, "CN_PATENT_ALLOW_SYSTEM_PYTHON": "1"}
    allowed = subprocess.run(
        [sys.executable, str(scripts / "run_python.py"), str(stdlib_script)],
        env=env_ok, capture_output=True, text=True, check=False,
    )
    assert allowed.returncode == 0, allowed.stderr
    assert "STDLIB_OK" in allowed.stdout

    # 即使开启回退，也必须拒绝仓库外脚本
    escape = subprocess.run(
        [sys.executable, str(scripts / "run_python.py"), "--allow-system-python", str(outside)],
        env=clean_env, capture_output=True, text=True, check=False,
    )
    assert escape.returncode == 3
    assert "拒绝执行仓库外脚本" in escape.stderr
