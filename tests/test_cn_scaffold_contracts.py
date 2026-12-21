"""重型 JSON 合同脚手架 scaffold_contracts.py 单元测试。"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAFFOLD = ROOT / "skills/cn-patent-application-creator/scripts/scaffold_contracts.py"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCAFFOLD), *args], capture_output=True, text=True, check=False)


def test_scaffold_all_four_contracts_and_protect_inputs(tmp_path):
    case = tmp_path / "demo-case"
    src = case / "02-申请文件"
    src.mkdir(parents=True)
    claims = src / "权利要求书.md"
    spec = src / "说明书.md"
    claims.write_text(
        "# 权利要求书\n\n"
        "1. 一种方法，其特征在于，包括：S100：获取输入数据；S110：输出目标结果。\n"
        "2. 根据权利要求1所述的方法，其特征在于，还包括校验步骤。\n",
        encoding="utf-8",
    )
    spec.write_text("# 示例方法\n\n## 技术领域\n\n数据处理。\n", encoding="utf-8")

    ledger = case / "01-检索/feature-ledger.json"
    r1 = _run("ledger", "--case-dir", str(case), "--claims", str(claims), "--specification", str(spec), "--output", str(ledger))
    assert r1.returncode == 0, r1.stderr
    ledger_data = json.loads(ledger.read_text(encoding="utf-8"))
    assert ledger_data["schema_id"] == "cn-patent-feature-ledger/v2"
    assert {s["artifact_id"]: s["sha256"] for s in ledger_data["source_artifacts"]} == {
        "claims": _sha(claims),
        "specification": _sha(spec),
    }

    arch = case / "03-审查工作区/claim-architecture.json"
    r2 = _run(
        "architecture", "--case-dir", str(case), "--claims", str(claims), "--specification", str(spec),
        "--feature-ledger", str(ledger), "--output", str(arch),
    )
    assert r2.returncode == 0, r2.stderr
    arch_data = json.loads(arch.read_text(encoding="utf-8"))
    assert arch_data["schema_id"] == "cn-patent-claim-architecture/v1"
    assert len(arch_data["method_claims"]) == 1
    assert [s["step_id"] for s in arch_data["method_claims"][0]["steps"]] == ["S100", "S110"]
    assert arch_data["core_protection_point"]["feature_ids"] == ["F001"]

    ism = case / "03-审查工作区/inventive-step-map.json"
    r3 = _run(
        "inventive-map", "--case-dir", str(case), "--claims", str(claims), "--specification", str(spec),
        "--feature-ledger", str(ledger), "--claim-architecture", str(arch), "--output", str(ism),
    )
    assert r3.returncode == 0, r3.stderr
    ism_data = json.loads(ism.read_text(encoding="utf-8"))
    assert ism_data["schema_id"] == "cn-patent-inventive-step-map/v1"
    assert [a["claim_set"] for a in ism_data["claim_assessments"]] == [[1], [1, 2]]
    assert any(r["ref_id"] == "COMMON_KNOWLEDGE" for r in ism_data["references"])

    brief = case / "03-审查工作区/附图/drawing-brief.json"
    r4 = _run(
        "drawing-brief", "--case-dir", str(case), "--claims", str(claims), "--specification", str(spec),
        "--feature-ledger", str(ledger), "--claim-architecture", str(arch), "--output", str(brief),
    )
    assert r4.returncode == 0, r4.stderr
    brief_data = json.loads(brief.read_text(encoding="utf-8"))
    assert brief_data["schema_id"] == "cn-patent-drawing-brief/v4"
    assert [e["id"] for e in brief_data["figures"][0]["elements"]] == ["S100", "S110"]
    assert brief_data["figures"][0]["method_claim_number"] == 1

    # 拒绝覆写输入文件
    bad = _run("ledger", "--case-dir", str(case), "--claims", str(claims), "--specification", str(spec), "--output", str(claims))
    assert bad.returncode == 3
