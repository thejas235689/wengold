from pathlib import Path

import pytest

from wengold.ledger.integrity import create_envelope, record_envelope, verify_envelope
from wengold.ledger.store import Ledger


def _envelope(tmp_path: Path):
    (tmp_path / "run.log").write_text("simulator completed\n", encoding="utf-8")
    return create_envelope(
        tmp_path,
        run_id="run-001",
        tool="iverilog",
        tool_version="12.0",
        command=["iverilog", "-g2012", "tb.sv"],
        outcome="passed",
        exit_code=0,
        seed=17,
        artifacts=["run.log"],
        source_revision="abc123",
        environment_fingerprint="env-sha256",
    )


def test_envelope_uses_full_sha256_and_verifies(tmp_path):
    envelope = _envelope(tmp_path)
    assert len(envelope["artifacts"][0]["sha256"]) == 64
    report = verify_envelope(tmp_path, envelope)
    assert report["ok"] is True
    assert report["execution_succeeded"] is True
    assert report["checked"] == 1


def test_modified_artifact_is_detected(tmp_path):
    envelope = _envelope(tmp_path)
    (tmp_path / "run.log").write_text("edited after run\n", encoding="utf-8")
    report = verify_envelope(tmp_path, envelope)
    assert report["ok"] is False
    assert report["execution_outcome"] == "passed"  # retain the recorded claim
    assert report["execution_succeeded"] is False  # cannot trust altered evidence
    assert any("digest mismatch" in issue for issue in report["issues"])


def test_path_traversal_and_absolute_paths_are_rejected(tmp_path):
    (tmp_path.parent / "outside.log").write_text("outside", encoding="utf-8")
    with pytest.raises(ValueError, match="escapes project root"):
        create_envelope(tmp_path, run_id="r", tool="sim", command=[],
                        outcome="passed", exit_code=0, artifacts=["../outside.log"])
    with pytest.raises(ValueError, match="absolute"):
        create_envelope(tmp_path, run_id="r", tool="sim", command=[],
                        outcome="passed", exit_code=0, artifacts=[str(tmp_path.parent / "outside.log")])


def test_duplicate_artifacts_are_rejected(tmp_path):
    (tmp_path / "a.log").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        create_envelope(tmp_path, run_id="r", tool="sim", command=[],
                        outcome="passed", exit_code=0, artifacts=["a.log", "a.log"])


def test_not_run_cannot_claim_exit_code(tmp_path):
    (tmp_path / "plan.md").write_text("not run", encoding="utf-8")
    with pytest.raises(ValueError, match="NOT_RUN"):
        create_envelope(tmp_path, run_id="r", tool="sim", command=[],
                        outcome="not_run", exit_code=0, artifacts=["plan.md"])


def test_failed_execution_is_integrity_valid_but_not_success(tmp_path):
    (tmp_path / "failure.log").write_text("fatal error", encoding="utf-8")
    envelope = create_envelope(tmp_path, run_id="r", tool="sim", command=["sim"],
                                outcome="failed", exit_code=1, artifacts=["failure.log"])
    report = verify_envelope(tmp_path, envelope)
    assert report["ok"] is True
    assert report["execution_outcome"] == "failed"
    assert report["execution_succeeded"] is False


def test_envelope_is_recorded_in_existing_ledger(tmp_path):
    envelope = _envelope(tmp_path)
    ledger = Ledger(tmp_path / "ledger.tof")
    record = record_envelope(ledger, envelope)
    assert record["kind"] == "evidence_envelope"
    assert ledger.audit().ok is True
    assert len(ledger) == 1


def test_symlink_escape_is_rejected(tmp_path):
    outside = tmp_path.parent / "external.log"
    outside.write_text("outside", encoding="utf-8")
    link = tmp_path / "linked.log"
    link.symlink_to(outside)
    with pytest.raises(ValueError, match="escapes project root"):
        create_envelope(tmp_path, run_id="r", tool="sim", command=[],
                        outcome="passed", exit_code=0, artifacts=["linked.log"])



def test_timeout_may_have_no_exit_code(tmp_path):
    (tmp_path / "timeout.log").write_text("timeout", encoding="utf-8")
    envelope = create_envelope(tmp_path, run_id="r", tool="sim", command=["sim"],
                                outcome="timed_out", exit_code=None, artifacts=["timeout.log"])
    report = verify_envelope(tmp_path, envelope)
    assert report["ok"] is True
    assert report["execution_succeeded"] is False


def test_pass_requires_zero_exit_code(tmp_path):
    (tmp_path / "run.log").write_text("error", encoding="utf-8")
    with pytest.raises(ValueError, match="requires exit_code 0"):
        create_envelope(tmp_path, run_id="r", tool="sim", command=["sim"],
                        outcome="passed", exit_code=1, artifacts=["run.log"])


@pytest.mark.parametrize("field", ["run_id", "tool", "command", "exit_code"])
def test_missing_run_metadata_is_invalid(tmp_path, field):
    envelope = _envelope(tmp_path)
    envelope["run"].pop(field)
    report = verify_envelope(tmp_path, envelope)
    assert not report["ok"]
    assert report["checked"] == 0


@pytest.mark.parametrize("field,value", [
    ("outcome", []), ("command", [1]), ("run_id", " "),
    ("exit_code", False), ("seed", True), ("tool_version", 1),
])
def test_malformed_run_metadata_is_invalid(tmp_path, field, value):
    envelope = _envelope(tmp_path)
    envelope["run"][field] = value
    assert not verify_envelope(tmp_path, envelope)["ok"]


def test_create_rejects_bad_optional_provenance(tmp_path):
    (tmp_path / "plan").write_text("draft")
    with pytest.raises(ValueError, match="source_revision"):
        create_envelope(tmp_path, run_id="r", tool="sim", command=[],
                        outcome="not_run", artifacts=["plan"], source_revision=17)
