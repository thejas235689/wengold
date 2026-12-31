from pathlib import Path

from wengold.quality_gates import GATES, evaluate_quality_gates


def _manifest(root: Path):
    (root / "rtl.sv").write_text("module dut;\nlogic valid;\nendmodule\n", encoding="utf-8")
    (root / "artifact.md").write_text("draft\ntraceability\n", encoding="utf-8")
    (root / "evidence.log").write_text("evidence\n", encoding="utf-8")
    rows = []
    for gate, policy in GATES.items():
        types = sorted(policy.get("required_artifact_types", {sorted(policy["artifact_types"])[0]}))
        for artifact_type in types:
            rows.append({
                "gate": gate,
                "artifact_id": gate + "-" + artifact_type,
                "artifact_type": artifact_type,
                "path": "artifact.md",
                "requirement_ids": ["AXI-REQ-001"],
                "rtl_refs": [{
                    "file": "rtl.sv", "line_start": 2, "line_end": 2,
                    "signals": ["valid"],
                }],
                "implementation": {
                    "file": "artifact.md", "line_start": 1, "line_end": 2,
                },
                "evidence": [
                    {"kind": kind, "path": "evidence.log", "result": "passed"}
                    for kind in policy["evidence"]
                ],
                "limitations": ["AXI reset stress remains to be run"],
            })
    return {"project": "axi4-nic-fabric", "artifacts": rows}


def test_all_six_gates_ready_when_contract_is_complete(tmp_path):
    report = evaluate_quality_gates(_manifest(tmp_path), tmp_path)
    assert report["gates_ready"] == 6
    assert report["overall_status"] == "READY_FOR_EXTERNAL_RATERS"
    assert all(g["status"] == "READY_FOR_RATING" for g in report["gates"].values())
    assert report["weighted_overall_score"] is None
    assert all(g["score"] is None for g in report["gates"].values())


def test_missing_gate_is_not_evaluated(tmp_path):
    manifest = _manifest(tmp_path)
    manifest["artifacts"] = [a for a in manifest["artifacts"] if a["gate"] != "rate-sva"]
    report = evaluate_quality_gates(manifest, tmp_path)
    assert report["gates"]["rate-sva"]["status"] == "NOT_EVALUATED"
    assert report["overall_status"] == "INCOMPLETE"


def test_missing_evidence_blocks_only_its_gate(tmp_path):
    manifest = _manifest(tmp_path)
    next(a for a in manifest["artifacts"] if a["gate"] == "rate-fcov")["evidence"] = []
    report = evaluate_quality_gates(manifest, tmp_path)
    assert report["gates"]["rate-fcov"]["status"] == "BLOCKED"
    assert report["gates"]["rate-testplan"]["status"] == "READY_FOR_RATING"


def test_missing_monitor_artifact_blocks_driver_monitor_gate(tmp_path):
    manifest = _manifest(tmp_path)
    manifest["artifacts"] = [
        a for a in manifest["artifacts"]
        if not (a["gate"] == "rate-monitors-and-drivers" and a["artifact_type"] == "monitor")
    ]
    report = evaluate_quality_gates(manifest, tmp_path)
    assert report["gates"]["rate-monitors-and-drivers"]["status"] == "BLOCKED"
    assert any("missing required artifact types: monitor" in issue
               for issue in report["gates"]["rate-monitors-and-drivers"]["issues"])


def test_path_traversal_is_rejected(tmp_path):
    manifest = _manifest(tmp_path)
    next(a for a in manifest["artifacts"] if a["gate"] == "rate-testplan")["implementation"]["file"] = "../outside.md"
    report = evaluate_quality_gates(manifest, tmp_path)
    assert report["gates"]["rate-testplan"]["status"] == "BLOCKED"
    assert any("escapes project root" in issue
               for issue in report["gates"]["rate-testplan"]["issues"])


def test_failed_evidence_is_visible_but_does_not_disappear(tmp_path):
    manifest = _manifest(tmp_path)
    next(a for a in manifest["artifacts"] if a["gate"] == "rate-sva")["evidence"][0]["result"] = "failed"
    report = evaluate_quality_gates(manifest, tmp_path)
    # Readiness means inspectable evidence, not a technical pass.
    assert report["gates"]["rate-sva"]["status"] == "READY_FOR_RATING"
    assert any(row["result"] == "failed" for row in report["gates"]["rate-sva"]["evidence"])


def test_absolute_path_inside_project_is_not_relative(tmp_path):
    manifest = _manifest(tmp_path)
    row = next(a for a in manifest["artifacts"] if a["gate"] == "rate-testplan")
    row["path"] = str(tmp_path / "artifact.md")
    report = evaluate_quality_gates(manifest, tmp_path)
    assert report["gates"]["rate-testplan"]["status"] == "BLOCKED"
    assert any("absolute paths" in issue for issue in report["gates"]["rate-testplan"]["issues"])


def test_malformed_artifact_and_result_are_blocked_without_typeerror(tmp_path):
    manifest = _manifest(tmp_path)
    row = next(a for a in manifest["artifacts"] if a["gate"] == "rate-testplan")
    row["artifact_type"] = []
    row["evidence"][0]["result"] = []
    row["rtl_refs"][0]["signals"] = [None]
    report = evaluate_quality_gates(manifest, tmp_path)
    assert report["gates"]["rate-testplan"]["status"] == "BLOCKED"
    assert report["gates"]["rate-sva"]["status"] == "READY_FOR_RATING"


def test_unknown_gate_is_not_silently_ignored(tmp_path):
    manifest = _manifest(tmp_path)
    manifest["artifacts"].append({"gate": []})
    report = evaluate_quality_gates(manifest, tmp_path)
    assert report["gates_ready"] == 6
    assert report["overall_status"] == "INCOMPLETE"
    assert report["manifest_issues"]


def test_duplicate_artifact_ids_block_the_gate(tmp_path):
    manifest = _manifest(tmp_path)
    row = next(a for a in manifest["artifacts"] if a["gate"] == "rate-testplan")
    manifest["artifacts"].append(row.copy())
    report = evaluate_quality_gates(manifest, tmp_path)
    assert report["gates"]["rate-testplan"]["status"] == "BLOCKED"
    assert any("duplicate artifact_id" in issue for issue in report["gates"]["rate-testplan"]["issues"])


def test_symlink_escape_blocks_gate(tmp_path):
    manifest = _manifest(tmp_path)
    outside = tmp_path.parent / (tmp_path.name + '-outside.md')
    outside.write_text('not project evidence')
    link = tmp_path / 'out.md'
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        __import__('pytest').skip('symlinks not supported')
    row = next(a for a in manifest["artifacts"] if a["gate"] == "rate-testplan")
    row["path"] = link.name
    assert evaluate_quality_gates(manifest, tmp_path)["gates"]["rate-testplan"]["status"] == "BLOCKED"
