"""Independent evidence gates for six external DV quality raters.

This module checks artifact traceability and evidence presence. It does not score
artifacts, prove correctness, or replace the six independent raters.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

GATES = {
    "rate-testplan": {"artifact_types": {"test_plan"}, "evidence": {"traceability_matrix"}},
    "rate-monitors-and-drivers": {
        "artifact_types": {"driver", "monitor", "agent"},
        "required_artifact_types": {"driver", "monitor"},
        "evidence": {"driver_compile", "protocol_monitor"},
    },
    "rate-scoreboard-and-predictor": {
        "artifact_types": {"scoreboard", "predictor"},
        "required_artifact_types": {"scoreboard", "predictor"},
        "evidence": {"scoreboard_simulation", "transaction_accounting"},
    },
    "rate-sva": {
        "artifact_types": {"assertions"},
        "evidence": {"assertion_run", "nonvacuity"},
    },
    "rate-fcov": {
        "artifact_types": {"functional_coverage"},
        "evidence": {"covergroup_review", "coverage_run"},
    },
    "rate-testcases": {
        "artifact_types": {"testcase", "test_suite"},
        "evidence": {"testcase_run", "plan_trace"},
    },
}


def _safe_file(root: Path, rel: Any, errors: list[str], label: str) -> Path | None:
    if not isinstance(rel, str) or not rel.strip():
        errors.append(f"{label}: missing project-relative path")
        return None
    if Path(rel).is_absolute():
        errors.append(f"{label}: absolute paths are not project-relative: {rel}")
        return None
    try:
        candidate = (root / rel).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        errors.append(f"{label}: invalid project path: {exc}")
        return None
    if not candidate.is_relative_to(root):
        errors.append(f"{label}: path escapes project root: {rel}")
        return None
    if not candidate.is_file():
        errors.append(f"{label}: file not found: {rel}")
        return None
    return candidate


def _check_lines(path: Path, start: Any, end: Any, errors: list[str], label: str) -> None:
    if type(start) is not int or type(end) is not int or start < 1 or end < start:
        errors.append(f"{label}: valid 1-based line_start and line_end are required")
        return
    try:
        count = len(path.read_text(encoding="utf-8").splitlines())
    except (OSError, UnicodeError):
        errors.append(f"{label}: file is not readable UTF-8 text")
        return
    if end > count:
        errors.append(f"{label}: line range {start}-{end} exceeds {count} lines")


def evaluate_quality_gates(manifest: dict[str, Any], project_root: str | Path) -> dict[str, Any]:
    """Return independent readiness states; never fabricate numeric rater scores.

    Each artifact must contain:
      gate, artifact_id, artifact_type, path, requirement_ids, rtl_refs,
      implementation {file,line_start,line_end}, evidence[], limitations[].
    """
    root = Path(project_root).resolve()
    if not isinstance(manifest, dict):
        raise ValueError("quality-gate manifest must be an object")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list):
        raise ValueError("quality-gate manifest requires an artifacts array")

    manifest_issues = []
    for index, artifact in enumerate(artifacts):
        if not isinstance(artifact, dict) or not isinstance(artifact.get("gate"), str) or artifact["gate"] not in GATES:
            manifest_issues.append(f"artifacts[{index}]: unknown or missing gate")
    results = {}
    for gate_id, policy in GATES.items():
        rows = [a for a in artifacts if isinstance(a, dict) and a.get("gate") == gate_id]
        errors: list[str] = []
        if not rows:
            results[gate_id] = {
                "status": "NOT_EVALUATED", "artifact_count": 0,
                "missing_evidence": sorted(policy["evidence"]),
                "issues": ["No artifact submitted for this rater"],
                "evidence": [], "score": None,
            }
            continue

        seen_evidence: set[str] = set()
        seen_types: set[str] = set()
        seen_ids: set[str] = set()
        evidence_records = []
        for index, artifact in enumerate(rows):
            label = f"{gate_id}[{index}]"
            artifact_type = artifact.get("artifact_type")
            if not isinstance(artifact_type, str) or artifact_type not in policy["artifact_types"]:
                errors.append(f"{label}: unsupported artifact_type")
            elif isinstance(artifact_type, str):
                seen_types.add(artifact_type)
            artifact_id = artifact.get("artifact_id")
            if not isinstance(artifact_id, str) or not artifact_id.strip():
                errors.append(f"{label}: missing artifact_id")
            elif artifact_id in seen_ids:
                errors.append(f"{label}: duplicate artifact_id: {artifact_id}")
            else:
                seen_ids.add(artifact_id)
            _safe_file(root, artifact.get("path"), errors, f"{label}.artifact")

            reqs = artifact.get("requirement_ids")
            if not isinstance(reqs, list) or not reqs or not all(
                isinstance(x, str) and x.strip() for x in reqs
            ):
                errors.append(f"{label}: requirement_ids must be a nonempty list")

            rtl_refs = artifact.get("rtl_refs")
            if not isinstance(rtl_refs, list) or not rtl_refs:
                errors.append(f"{label}: at least one RTL file/line/signal reference is required")
            else:
                for n, ref in enumerate(rtl_refs):
                    ref_label = f"{label}.rtl_refs[{n}]"
                    if (not isinstance(ref, dict) or not isinstance(ref.get("signals"), list)
                            or not ref["signals"] or not all(isinstance(x, str) and x.strip() for x in ref["signals"])):
                        errors.append(f"{ref_label}: signal names are required")
                        continue
                    source = _safe_file(root, ref.get("file"), errors, ref_label)
                    if source:
                        _check_lines(source, ref.get("line_start"), ref.get("line_end"), errors, ref_label)

            impl = artifact.get("implementation")
            if not isinstance(impl, dict):
                errors.append(f"{label}: implementation file/line reference is required")
            else:
                impl_path = _safe_file(root, impl.get("file"), errors, f"{label}.implementation")
                if impl_path:
                    _check_lines(impl_path, impl.get("line_start"), impl.get("line_end"),
                                 errors, f"{label}.implementation")

            limitations = artifact.get("limitations")
            if not isinstance(limitations, list) or not limitations or not all(
                isinstance(x, str) and x.strip() for x in limitations
            ):
                errors.append(f"{label}: limitations must be explicit (use 'None known' only after review)")

            evidence = artifact.get("evidence")
            if not isinstance(evidence, list) or not evidence:
                errors.append(f"{label}: evidence array is required")
                continue
            for n, item in enumerate(evidence):
                ev_label = f"{label}.evidence[{n}]"
                if not isinstance(item, dict) or not isinstance(item.get("kind"), str):
                    errors.append(f"{ev_label}: evidence kind is required")
                    continue
                ev_path = _safe_file(root, item.get("path"), errors, ev_label)
                if ev_path:
                    seen_evidence.add(item["kind"])
                    if "line_start" in item or "line_end" in item:
                        _check_lines(ev_path, item.get("line_start"), item.get("line_end"),
                                     errors, ev_label)
                result = item.get("result")
                if not isinstance(result, str) or result not in {"observed", "passed", "failed", "inconclusive"}:
                    errors.append(f"{ev_label}: result must be observed/passed/failed/inconclusive")
                elif ev_path:
                    # Preserve observed status (including failure) for the rater.
                    # Structural readiness is never an execution PASS.
                    evidence_records.append({"artifact_id": artifact_id,
                                             "kind": item["kind"],
                                             "path": ev_path.relative_to(root).as_posix(),
                                             "result": result})

        missing_types = sorted(policy.get("required_artifact_types", set()) - seen_types)
        if missing_types:
            errors.append("missing required artifact types: " + ", ".join(missing_types))
        missing = sorted(policy["evidence"] - seen_evidence)
        if missing:
            errors.append("missing required evidence kinds: " + ", ".join(missing))
        results[gate_id] = {
            "status": "READY_FOR_RATING" if not errors else "BLOCKED",
            "artifact_count": len(rows), "missing_evidence": missing,
            "issues": errors, "evidence": evidence_records, "score": None,
        }

    ready = sum(row["status"] == "READY_FOR_RATING" for row in results.values())
    return {
        "schema_version": "1.0",
        "project": manifest.get("project", "unnamed"),
        "overall_status": "READY_FOR_EXTERNAL_RATERS" if ready == len(GATES) and not manifest_issues else "INCOMPLETE",
        "manifest_issues": manifest_issues,
        "gates_ready": ready,
        "gates_total": len(GATES),
        "gates": results,
        "score_policy": "No numeric score is generated; each external rater owns its criterion score.",
        "weighted_overall_score": None,
    }
