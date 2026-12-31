from __future__ import annotations

from pathlib import Path
import hashlib
import pytest

from wengold.tools.outcome import ToolOutcome
from wengold.verification import formal_agents, repair_agents
from wengold.verification.orchestration import AgentStatus


def _formal_agent(tmp_path, monkeypatch, *, proof_mode="prove", actual_mode="prove", parsed=ToolOutcome.PASS):
    manifest = tmp_path / "flows" / "formal.json"
    manifest.parent.mkdir()
    sby_dir = tmp_path / "formal"
    sby_dir.mkdir()
    (sby_dir / "top.sby").write_text(
        "[options]\nmode " + actual_mode + "\n[engines]\nsmtbmc\n")
    manifest.write_text('{"kind":"formal","engine":"symbiyosys","proof_mode":"' +
                        proof_mode + '","argv":["sby","-f","formal/top.sby"]}')
    agent = formal_agents.SymbiYosysManifestAgent(tmp_path, "flows/formal.json")
    spec = {
        "kind": "formal", "artifacts_expected": ["formal/PASS"],
        "argv": ["sby", "-f", "formal/top.sby"], "executable": "/usr/bin/sby",
        "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        "inputs_sha256": {"formal/top.sby": hashlib.sha256((sby_dir / "top.sby").read_bytes()).hexdigest()},
    }
    monkeypatch.setattr(formal_agents, "inspect_manifest", lambda *_: spec)
    monkeypatch.setattr(formal_agents, "execute_manifest", lambda *_, **kwargs: {
        "ok": parsed is ToolOutcome.PASS,
        "status": "tool_completed" if parsed is ToolOutcome.PASS else "tool_failed",
        "exit_code": 0 if parsed is ToolOutcome.PASS else 1,
        "log": "DONE (PASS, rc=0)" if parsed is ToolOutcome.PASS else "DONE (FAIL, rc=1)",
        "input_unchanged": True,
        "inputs_sha256": {"rtl/top.sv": "a" * 64},
        "artifacts_sha256": {"formal/PASS": "b" * 64},
        "missing_artifacts": [], "stale_artifacts": [],
    })
    return agent


def test_formal_agent_requires_unbounded_prove_mode(tmp_path, monkeypatch):
    agent = _formal_agent(tmp_path, monkeypatch, proof_mode="bmc")
    report = agent.execute({})
    assert report.status is AgentStatus.BLOCKED
    assert "unbounded proof required" in report.findings[0]
    assert "BMC/cover" in report.findings[0]


def test_formal_agent_requires_parsed_sby_pass_and_fresh_evidence(tmp_path, monkeypatch):
    agent = _formal_agent(tmp_path, monkeypatch)
    report = agent.execute({})
    assert report.status is AgentStatus.PASS
    assert report.outputs["formal:flows/formal.json"]["status"] == "symbiyosys_proof_pass"
    assert report.evidence_refs == ("formal/PASS",)


def test_formal_counterexample_is_fail_not_pass(tmp_path, monkeypatch):
    agent = _formal_agent(tmp_path, monkeypatch, parsed=ToolOutcome.FAIL)
    report = agent.execute({})
    assert report.status is AgentStatus.FAIL
    assert not report.outputs


def test_repair_proposal_never_modifies_rtl(tmp_path):
    rtl = tmp_path / "rtl" / "top.sv"
    rtl.parent.mkdir()
    original = "module top;\n  assign ready = valid;\nendmodule\n"
    rtl.write_text(original)
    agent = repair_agents.RepairProposalAgent(
        tmp_path, "rtl/top.sv",
        {"category": "assertion_failure", "file": "rtl/top.sv",
         "log": "ready = valid"},
    )
    report = agent.execute({})
    assert report.status is AgentStatus.PASS
    payload = report.outputs["repair_proposal:rtl/top.sv"]
    assert payload["status"] == "proposal_only_requires_engineer_approval"
    assert payload["source_unchanged"] is True
    assert payload["verification_status"] == "NOT_RUN"
    assert rtl.read_text() == original


def test_repair_proposal_rejects_path_escape(tmp_path):
    agent = repair_agents.RepairProposalAgent(
        tmp_path, "../outside.sv", {"category": "unknown"}
    )
    report = agent.execute({})
    assert report.status is AgentStatus.BLOCKED


def test_formal_agent_checks_actual_sby_file_not_only_manifest_claim(tmp_path, monkeypatch):
    agent = _formal_agent(tmp_path, monkeypatch, proof_mode="prove", actual_mode="bmc")
    report = agent.execute({})
    assert report.status is AgentStatus.BLOCKED
    assert "actual .sby" in report.findings[0]


def test_approved_repair_writes_separate_candidate_and_preserves_source(tmp_path):
    rtl = tmp_path / "rtl" / "top.sv"
    rtl.parent.mkdir()
    original = "module top;\nendmodule\n"
    rtl.write_text(original)
    report = repair_agents.RepairProposalAgent(
        tmp_path, "rtl/top.sv",
        {"category": "assertion_failure", "file": "rtl/top.sv", "log": "ready mismatch"},
    ).execute({})
    payload = report.outputs["repair_proposal:rtl/top.sv"]
    with __import__("pytest").raises(PermissionError):
        repair_agents.approve_candidate_copy(
            tmp_path, payload, expected_source_sha256=payload["source_sha256"],
            expected_candidate_sha256=payload["candidate_sha256"])
    result = repair_agents.approve_candidate_copy(
        tmp_path, payload, approved=True,
        expected_source_sha256=payload["source_sha256"],
        expected_candidate_sha256=payload["candidate_sha256"])
    candidate = tmp_path / result["candidate_path"]
    assert candidate.is_file()
    assert candidate.read_text() == payload["candidate_text"]
    assert rtl.read_text() == original
    assert result["verification_status"] == "NOT_RUN"
    with __import__("pytest").raises(FileExistsError):
        repair_agents.approve_candidate_copy(
            tmp_path, payload, approved=True,
            expected_source_sha256=payload["source_sha256"],
            expected_candidate_sha256=payload["candidate_sha256"])


def test_approved_repair_rejects_stale_source(tmp_path):
    rtl = tmp_path / "rtl" / "top.sv"
    rtl.parent.mkdir()
    rtl.write_text("module top;\nendmodule\n")
    report = repair_agents.RepairProposalAgent(
        tmp_path, "rtl/top.sv",
        {"category": "assertion_failure", "file": "rtl/top.sv", "log": "ready mismatch"},
    ).execute({})
    payload = report.outputs["repair_proposal:rtl/top.sv"]
    rtl.write_text("module top; // edited after proposal\nendmodule\n")
    with __import__("pytest").raises(RuntimeError, match="source RTL changed"):
        repair_agents.approve_candidate_copy(
            tmp_path, payload, approved=True,
            expected_source_sha256=payload["source_sha256"],
            expected_candidate_sha256=payload["candidate_sha256"])


def test_formal_refuses_sby_config_not_a_declared_input(tmp_path, monkeypatch):
    agent = _formal_agent(tmp_path, monkeypatch)
    original = formal_agents.inspect_manifest
    monkeypatch.setattr(formal_agents, "inspect_manifest",
                        lambda *a: {**original(*a), "inputs_sha256": {}})
    monkeypatch.setattr(formal_agents, "execute_manifest",
                        lambda *a, **k: pytest.fail("undeclared .sby must not execute"))
    report = agent.execute({})
    assert report.status is AgentStatus.BLOCKED
    assert "undeclared config" in report.findings[0]


def test_formal_refuses_other_executable_and_ambiguous_mode(tmp_path, monkeypatch):
    agent = _formal_agent(tmp_path, monkeypatch)
    original = formal_agents.inspect_manifest
    monkeypatch.setattr(formal_agents, "inspect_manifest",
                        lambda *a: {**original(*a), "executable": "/usr/bin/python3"})
    monkeypatch.setattr(formal_agents, "execute_manifest",
                        lambda *a, **k: pytest.fail("non-SBY executable must not execute"))
    report = agent.execute({})
    assert report.status is AgentStatus.BLOCKED
    assert "sby executable" in report.findings[0]
    config = tmp_path / "formal/top.sby"
    config.write_text("[options]\nmode prove\nmode bmc\n[engines]\nsmtbmc\n")
    monkeypatch.setattr(formal_agents, "inspect_manifest", lambda *a: {
        **original(*a), "inputs_sha256": {
            "formal/top.sby": hashlib.sha256(config.read_bytes()).hexdigest()}})
    assert agent.execute({}).status is AgentStatus.BLOCKED


def test_repair_candidate_refuses_symlink_without_outside_write(tmp_path):
    root = tmp_path / "project"
    rtl = root / "rtl/top.sv"
    rtl.parent.mkdir(parents=True)
    rtl.write_text("module top; endmodule\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "results").symlink_to(outside, target_is_directory=True)
    payload = repair_agents.RepairProposalAgent(root, "rtl/top.sv",
        {"category": "unknown"}).execute({}).outputs["repair_proposal:rtl/top.sv"]
    with pytest.raises(ValueError, match="symlink"):
        repair_agents.approve_candidate_copy(root, payload, approved=True,
            expected_source_sha256=payload["source_sha256"],
            expected_candidate_sha256=payload["candidate_sha256"])
    assert list(outside.iterdir()) == []
    assert rtl.read_text() == "module top; endmodule\n"


def test_repair_source_byte_changes_including_line_endings_are_stale(tmp_path):
    rtl = tmp_path / "rtl/top.sv"
    rtl.parent.mkdir()
    rtl.write_bytes(b"module top; endmodule\r\n")
    payload = repair_agents.RepairProposalAgent(tmp_path, "rtl/top.sv",
        {"category": "unknown"}).execute({}).outputs["repair_proposal:rtl/top.sv"]
    rtl.write_bytes(b"module top; endmodule\n")
    with pytest.raises(RuntimeError, match="source RTL changed"):
        repair_agents.approve_candidate_copy(tmp_path, payload, approved=True,
            expected_source_sha256=payload["source_sha256"],
            expected_candidate_sha256=payload["candidate_sha256"])
