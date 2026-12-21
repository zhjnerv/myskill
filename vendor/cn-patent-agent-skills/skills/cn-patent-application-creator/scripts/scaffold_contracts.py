#!/usr/bin/env python3
"""为中国专利四类重型 JSON 合同生成预填骨架（纯标准库，自动绑定当前 SHA-256）。

子命令：
  ledger         生成 cn-patent-feature-ledger/v2 骨架
  architecture   生成 cn-patent-claim-architecture/v1 骨架
  inventive-map  生成 cn-patent-inventive-step-map/v1 骨架
  drawing-brief  生成 cn-patent-drawing-brief/v4 骨架
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_THIS_DIR = Path(__file__).resolve().parent
_REPO_SCRIPTS = _THIS_DIR.parents[2] / "scripts"
for _extra in (str(_THIS_DIR), str(_REPO_SCRIPTS)):
    if _extra not in sys.path:
        sys.path.insert(0, _extra)

from cn_drafting_io import DraftingOutputGuard  # noqa: E402
from cn_patent_common.claims_parser import parse_numbered_claims  # noqa: E402
from cn_patent_common.io_utils import (  # noqa: E402
    load_json_object,
    read_utf8_no_bom,
    resolve_under,
    sha256_file,
)
from validate_claim_architecture import claim_references  # noqa: E402

STEP_DEF_RE = re.compile(r"(S\d{3})\s*[：:]\s*([^；;。\n]+)")


def _rel_path(case_dir: Path, path: Path) -> str:
    return path.resolve().relative_to(case_dir.resolve()).as_posix()


def _source_entry(case_dir: Path, artifact_id: str, path: Path) -> dict[str, str]:
    resolved = resolve_under(case_dir, str(path), f"来源{artifact_id}")
    if not resolved.is_file():
        raise FileNotFoundError(f"来源文件不存在：{resolved}")
    return {
        "artifact_id": artifact_id,
        "path": _rel_path(case_dir, resolved),
        "sha256": sha256_file(resolved),
    }


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _extract_method_steps(claim_text: str) -> list[dict[str, str]]:
    return [
        {"step_id": m.group(1), "action": m.group(2).strip(), "role": "action"}
        for m in STEP_DEF_RE.finditer(claim_text)
    ]


def build_ledger_scaffold(case_dir: Path, claims_path: Path, spec_path: Path, case_id: str) -> dict[str, Any]:
    claims_text = read_utf8_no_bom(claims_path, "权利要求书")
    claims = parse_numbered_claims(claims_text)
    if not claims:
        raise ValueError("权利要求书中未解析到编号权利要求")
    first_claim = min(claims)
    return {
        "schema_id": "cn-patent-feature-ledger/v2",
        "case_id": case_id,
        "generated_at": _today(),
        "source_artifacts": [
            _source_entry(case_dir, "claims", claims_path),
            _source_entry(case_dir, "specification", spec_path),
        ],
        "features": [
            {
                "feature_id": "F001",
                "name": "待填写区别特征名称",
                "statement": "待填写含条件/位置/参数/绑定/时序限定的完整表述",
                "classification": "distinguishing",
                "prior_art_status": {
                    "verdict": "not_searched",
                    "cited_docs": [],
                    "note": "待按检索结果更新",
                },
                "technical_effect": "",
                "claim_sites": [{"claim_number": first_claim, "part": "characterizing"}],
                "spec_sites": [{"section": "具体实施方式", "anchor": "待填写说明书原文锚点"}],
                "drawing_sites": [],
                "flow": {
                    "action_phase": "runtime_processing",
                    "input_objects": ["待填写输入对象"],
                    "processing_actor": "待填写执行主体",
                    "action": "待填写动作",
                    "output_objects": ["待填写输出对象"],
                    "downstream_feature_ids": [],
                    "exception_path_ids": [],
                },
            }
        ],
        "claim_flows": [
            {
                "claim_number": first_claim,
                "claim_type": "method" if STEP_DEF_RE.search(claims[first_claim]) else "apparatus",
                "entry_feature_ids": ["F001"],
                "ordered_feature_ids": ["F001"],
                "merge_feature_ids": [],
                "normal_exit_feature_ids": ["F001"],
                "exception_path_ids": [],
                "storage_feature_ids": [],
            }
        ],
        "method_system_pairs": [],
        "exception_paths": [],
    }


def build_architecture_scaffold(
    case_dir: Path,
    claims_path: Path,
    spec_path: Path,
    ledger_path: Path,
    case_id: str,
) -> dict[str, Any]:
    claims_text = read_utf8_no_bom(claims_path, "权利要求书")
    claims = parse_numbered_claims(claims_text)
    if not claims:
        raise ValueError("权利要求书中未解析到编号权利要求")
    ledger = load_json_object(ledger_path, "特征台账")
    distinguishing_ids = [
        item["feature_id"]
        for item in (ledger.get("features") or [])
        if isinstance(item, dict) and item.get("classification") == "distinguishing" and isinstance(item.get("feature_id"), str)
    ]

    independent_claims = []
    inheritance_edges = []
    method_claims = []
    for number in sorted(claims):
        text = claims[number]
        refs = claim_references(text)
        if not refs:
            independent_claims.append({
                "claim_number": number,
                "carrier_role": "待确认（method / system / apparatus / medium）",
                "formula_count": len(re.findall(r"\$[^$\n]+\$", text)),
                "review": {"status": "pending", "statement": ""},
            })
        else:
            mode = "alternative" if len(refs) > 1 else "single"
            inheritance_edges.append({
                "claim_number": number,
                "parent_claim_numbers": refs,
                "reference_mode": mode,
                "exclusive_ports_used": [],
            })
        steps = _extract_method_steps(text)
        if steps:
            method_claims.append({
                "claim_number": number,
                "steps": steps,
                "decisions": [],
                "loops": [],
            })

    core_point: dict[str, Any] = {}
    if 1 in claims and 2 in claims and claim_references(claims[2]) == [1]:
        core_point = {
            "claim_number": 2,
            "parent_claim_number": 1,
            "feature_ids": distinguishing_ids,
            "statement": "待填写权利要求2的核心保护点说明",
            "review": {"status": "pending", "statement": "", "reviewed_at": ""},
        }

    return {
        "schema_id": "cn-patent-claim-architecture/v1",
        "case_id": case_id,
        "generated_at": _today(),
        "source_artifacts": [
            _source_entry(case_dir, "claims", claims_path),
            _source_entry(case_dir, "specification", spec_path),
            _source_entry(case_dir, "feature_ledger", ledger_path),
        ],
        "independent_claims": independent_claims,
        "inheritance_edges": inheritance_edges,
        "exclusive_ports": [],
        "method_claims": method_claims,
        "core_protection_point": core_point,
    }


def build_inventive_map_scaffold(
    case_dir: Path,
    claims_path: Path,
    spec_path: Path,
    ledger_path: Path,
    arch_path: Path,
    case_id: str,
) -> dict[str, Any]:
    claims_text = read_utf8_no_bom(claims_path, "权利要求书")
    claims = parse_numbered_claims(claims_text)
    if not claims:
        raise ValueError("权利要求书中未解析到编号权利要求")
    ledger = load_json_object(ledger_path, "特征台账")
    dist_features = [
        item["feature_id"]
        for item in (ledger.get("features") or [])
        if isinstance(item, dict) and item.get("classification") == "distinguishing" and isinstance(item.get("feature_id"), str)
    ]
    cells: list[dict[str, Any]] = []
    for fid in dist_features:
        cells.append({
            "feature_id": fid,
            "ref_id": "D1",
            "disclosed": "no",
            "searched_scope": "待填写 D1 检索范围或改为 yes/partial 并附 locator",
        })
        cells.append({
            "feature_id": fid,
            "ref_id": "COMMON_KNOWLEDGE",
            "common_knowledge_risk": "low",
            "evidence_type": "待填写公知常识判断依据",
        })

    independent_numbers = sorted(num for num, text in claims.items() if not claim_references(text))
    claim_assessments: list[dict[str, Any]] = []
    for k in independent_numbers:
        claim_assessments.append({
            "claim_set": [k],
            "grade": None,
            "review": {"status": "pending", "statement": ""},
        })
        follower = k + 1
        if follower in claims and claim_references(claims[follower]) == [k]:
            claim_assessments.append({
                "claim_set": [k, follower],
                "grade": None,
                "review": {"status": "pending", "statement": ""},
            })

    return {
        "schema_id": "cn-patent-inventive-step-map/v1",
        "case_id": case_id,
        "source_artifacts": [
            _source_entry(case_dir, "claims", claims_path),
            _source_entry(case_dir, "specification", spec_path),
            _source_entry(case_dir, "feature_ledger", ledger_path),
            _source_entry(case_dir, "claim_architecture", arch_path),
        ],
        "references": [
            {"ref_id": "D1", "role": "closest", "citation": "待填写最接近现有技术文献号与公开日"},
            {"ref_id": "COMMON_KNOWLEDGE", "role": "common_knowledge", "citation": "本领域公知常识虚拟条目"},
        ],
        "cells": cells,
        "couplings": [],
        "claim_assessments": claim_assessments,
    }


def build_drawing_brief_scaffold(
    case_dir: Path,
    claims_path: Path,
    spec_path: Path,
    ledger_path: Path,
    arch_path: Path,
    case_id: str,
) -> dict[str, Any]:
    arch = load_json_object(arch_path, "权利要求架构合同")
    method_claims = arch.get("method_claims") or []
    elements: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []
    step_bindings: list[dict[str, Any]] = []
    method_claim_number = None
    if method_claims and isinstance(method_claims[0], dict):
        method_claim_number = method_claims[0].get("claim_number")
        steps = method_claims[0].get("steps") or []
        prev_id = None
        for idx, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                continue
            sid = str(step.get("step_id") or f"S{100 + idx * 10}")
            action = str(step.get("action") or "待填写步骤动作")
            elements.append({
                "id": sid,
                "label": action,
                "kind": "start_end" if idx in (1, len(steps)) else "step",
                "reference_sign": sid,
                "source_anchor": action[:20],
            })
            step_bindings.append({"step_id": sid, "element_id": sid})
            if prev_id is not None:
                relations.append({
                    "id": f"R{idx - 1}",
                    "source": prev_id,
                    "target": sid,
                    "kind": "control",
                    "preferred_direction": "vertical",
                    "route_channel": "main",
                    "direct_connection_required": True,
                    "source_anchor": action[:20],
                })
            prev_id = sid

    figure: dict[str, Any] = {
        "figure_number": 1,
        "title": "待填写图1名称",
        "file_stem": "图1-待填写图1名称",
        "diagram_type": "method_flowchart" if method_claim_number is not None else "system_block",
        "orientation": "portrait",
        "style_profile": "patent_monochrome",
        "primary_question": "待填写本图唯一核心问题",
        "reading_direction": "top_to_bottom",
        "complexity_budget": {"max_nodes": 15, "max_layers": 8},
        "purpose": "待填写图1表达目的",
        "claim_numbers": [method_claim_number] if isinstance(method_claim_number, int) else [1],
        "spec_anchors": ["待填写说明书锚点"],
        "elements": elements,
        "relations": relations,
        "normal_exits": [elements[-1]["id"]] if elements else [],
        "exception_exits": [],
        "outputs": {
            "drawio": "02-申请文件/说明书附图/图1-待填写图1名称.drawio",
            "preview_png": "03-审查工作区/附图/preview/图1-待填写图1名称.png",
            "final_png": "02-申请文件/说明书附图/图1-待填写图1名称.png",
            "export_report": "03-审查工作区/附图/export/图1-export.json",
        },
    }
    if isinstance(method_claim_number, int):
        figure["method_claim_number"] = method_claim_number
        figure["step_bindings"] = step_bindings
        figure["decision_bindings"] = []
        figure["loop_bindings"] = []

    return {
        "schema_id": "cn-patent-drawing-brief/v4",
        "case_id": case_id,
        "production_skill": "drawio-skill",
        "generated_at": _today(),
        "source_artifacts": [
            _source_entry(case_dir, "claims", claims_path),
            _source_entry(case_dir, "specification", spec_path),
            _source_entry(case_dir, "feature_ledger", ledger_path),
            _source_entry(case_dir, "claim_architecture", arch_path),
        ],
        "output_root": "02-申请文件/说明书附图",
        "visual_review_path": "03-审查工作区/附图/visual-review.json",
        "global_constraints": {
            "color_policy": {
                "mode": "monochrome",
                "grayscale_safe": True,
                "color_semantics_redundant": True,
                "max_nonwhite_fills": 0,
                "allowed_fill_colors": ["#FFFFFF"],
                "allowed_stroke_colors": ["#202020"],
                "palette_asset": "assets/patent-monochrome.json",
            },
            "figure_number_on_canvas": False,
            "edge_labels_allowed": True,
            "annotation_nodes_may_be_edge_endpoints": False,
            "native_edge_labels_required": True,
            "separate_relation_label_nodes_allowed": False,
            "official_drawio_export_required": True,
            "visual_review_required": True,
            "minimum_png_dpi": 300,
            "png_margin_policy": {
                "crop_to_diagram_required": True,
                "target_border_pixels": 10,
                "maximum_margin_pixels": 20,
                "white_threshold": 245,
            },
            "node_text_policy": {
                "reference_page_width": 827,
                "reference_page_height": 1169,
                "minimum_font_size": 14,
                "maximum_width_to_font_size_ratio": 18,
                "maximum_frame_to_text_height_ratio": 2,
                "maximum_chinese_characters_per_line": 12,
                "horizontal_padding": 8,
                "vertical_padding": 4,
                "line_height_factor": 1.2,
                "maximum_wrapped_lines": 4,
                "wrap_required": True,
                "font_autoshrink_allowed": False,
            },
            "vertical_spacing_policy": {
                "minimum_effective_blank_to_font_height_ratio": 2,
                "maximum_effective_blank_to_font_height_ratio": 3,
                "subtract_native_edge_label_text_height": True,
                "subtract_arrowhead_height": True,
                "default_edge_label_font_size": 12,
                "default_arrowhead_height": 6,
            },
            "node_shape_policy": {
                "cylinder_requires_data_store_kind": True,
                "cylinder_label_pattern": "存储|记录|数据库|数据表|缓存|仓库",
            },
            "relation_label_policy": {
                "minimum_font_to_node_font_ratio": 2.0 / 3.0,
                "minimum_vertical_clearance_in_arrowhead_heights": 1,
                "default_arrowhead_height": 6,
                "centered_vertical_label_required": True,
                "vertical_label_center_tolerance": 0.1,
            },
        },
        "figures": [figure],
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--case-dir", required=True, type=Path)
        p.add_argument("--claims", required=True, type=Path)
        p.add_argument("--specification", required=True, type=Path)
        p.add_argument("--output", required=True, type=Path)
        p.add_argument("--case-id", help="可选：默认取案件目录名")

    add_common(sub.add_parser("ledger", help="生成 feature-ledger v2 骨架"))

    arch_p = sub.add_parser("architecture", help="生成 claim-architecture v1 骨架")
    add_common(arch_p)
    arch_p.add_argument("--feature-ledger", required=True, type=Path)

    ism_p = sub.add_parser("inventive-map", help="生成 inventive-step-map v1 骨架")
    add_common(ism_p)
    ism_p.add_argument("--feature-ledger", required=True, type=Path)
    ism_p.add_argument("--claim-architecture", required=True, type=Path)

    brief_p = sub.add_parser("drawing-brief", help="生成 drawing-brief v4 骨架")
    add_common(brief_p)
    brief_p.add_argument("--feature-ledger", required=True, type=Path)
    brief_p.add_argument("--claim-architecture", required=True, type=Path)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    case_dir = args.case_dir.resolve()
    case_id = args.case_id or case_dir.name
    claims = args.claims.resolve()
    spec = args.specification.resolve()
    inputs = [claims, spec]
    if hasattr(args, "feature_ledger"):
        inputs.append(args.feature_ledger.resolve())
    if hasattr(args, "claim_architecture"):
        inputs.append(args.claim_architecture.resolve())

    try:
        guard = DraftingOutputGuard(inputs, [args.output.resolve()])
        if args.command == "ledger":
            payload = build_ledger_scaffold(case_dir, claims, spec, case_id)
        elif args.command == "architecture":
            payload = build_architecture_scaffold(case_dir, claims, spec, args.feature_ledger.resolve(), case_id)
        elif args.command == "inventive-map":
            payload = build_inventive_map_scaffold(
                case_dir, claims, spec, args.feature_ledger.resolve(), args.claim_architecture.resolve(), case_id,
            )
        else:
            payload = build_drawing_brief_scaffold(
                case_dir, claims, spec, args.feature_ledger.resolve(), args.claim_architecture.resolve(), case_id,
            )
        guard.write_texts([json.dumps(payload, ensure_ascii=False, indent=2) + "\n"])
    except (OSError, ValueError) as exc:
        print(f"生成骨架失败：{exc}", file=sys.stderr)
        return 3
    print(json.dumps({"status": "SCAFFOLD_CREATED", "schema_id": payload["schema_id"], "output": str(args.output.resolve())}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
