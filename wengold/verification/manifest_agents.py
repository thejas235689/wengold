"""Bounded Loop & Stitch adapters for explicitly selected local EDA manifests."""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Mapping

from ..dv_pipeline import run_regression
from ..eda_flows import inspect_manifest
from ..ledger.store import Ledger
from .formal_agents import SymbiYosysManifestAgent
from .orchestration import (
    AgentReport, AgentStatus, AgentTask, LoopPolicy,
    LoopStitchCoordinator, LoopStitchResult,
)

_ALLOWED_KINDS = {"simulation", "uvm", "rustdv_sim", "pss"}


def _selection(manifests: Iterable[str]) -> tuple[str, ...]:
    selected = tuple(dict.fromkeys(str(item).strip() for item in manifests if str(item).strip()))
    if not selected:
        raise ValueError("select at least one reviewed regression manifest")
    if len(selected) > 20:
        raise ValueError("at most 20 regression manifests may be run in one orchestration")
    return selected


def review_manifests(project_root: str | Path, manifests: Iterable[str]) -> dict[str, dict]:
    """Capture the commands, hashes, inputs and expected evidence for human review."""
    return {rel: inspect_manifest(project_root, rel) for rel in _selection(manifests)}


class ReviewedManifestAgent:
    """A single explicitly selected, project-local regression manifest."""

    def __init__(self, project_root: str | Path, manifest_rel: str,
                 reviewed: dict | None = None) -> None:
        self.project_root = Path(project_root).resolve()
        self.manifest_rel = manifest_rel
        self.reviewed = reviewed
        self.task = AgentTask("manifest:" + manifest_rel)

    def execute(self, context) -> AgentReport:
        try:
            manifest = inspect_manifest(self.project_root, self.manifest_rel)
            if self.reviewed is not None and manifest != self.reviewed:
                raise RuntimeError("reviewed manifest or its input/executable changed; review again")
            if manifest["kind"] not in _ALLOWED_KINDS:
                return AgentReport(self.task.agent_id, AgentStatus.BLOCKED,
                    findings=(f"flow kind {manifest['kind']!r} is not a supported regression agent",))
            # Bind execution to the exact inspected recipe, including for API callers.
            result = run_regression(self.project_root, self.manifest_rel,
                                    reviewed=manifest)
        except RuntimeError as exc:
            return AgentReport(self.task.agent_id, AgentStatus.BLOCKED, findings=(str(exc),))
        except (OSError, ValueError) as exc:
            return AgentReport(self.task.agent_id, AgentStatus.ERROR,
                               findings=(f"{type(exc).__name__}: {exc}",))

        status, exit_code = result.get("status"), result.get("exit_code")
        artifacts = tuple(sorted(result.get("artifacts_sha256", {}).keys()))
        if (result.get("ok") is True and result.get("gate") == "tool_evidence_present"
                and exit_code == 0 and result.get("input_unchanged") is True and artifacts):
            return AgentReport(self.task.agent_id, AgentStatus.PASS,
                outputs={"manifest:" + self.manifest_rel: result},
                findings=(result.get("note", "real tool run and declared artifacts verified"),),
                evidence_refs=artifacts)
        if status == "input_changed_during_run":
            agent_status = AgentStatus.INCONCLUSIVE
        elif type(exit_code) is int and exit_code != 0:
            # The underlying runner can prioritize evidence_missing/stale_evidence
            # in its status while retaining an actual nonzero process exit.
            # Report the failed tool execution without claiming a DUT defect.
            agent_status = AgentStatus.FAIL
        elif status == "tool_unavailable":
            agent_status = AgentStatus.BLOCKED
        else:
            agent_status = AgentStatus.INCONCLUSIVE
        return AgentReport(self.task.agent_id, agent_status,
            findings=(f"manifest {self.manifest_rel}: {status}; exit_code={exit_code}; "
                      f"missing={result.get('missing_artifacts', [])}; "
                      f"stale={result.get('stale_artifacts', [])}",),
            evidence_refs=artifacts, retryable=False)


def run_reviewed_manifests(project_root: str | Path, manifests: Iterable[str], *,
                           reviewed: Mapping[str, dict] | None = None,
                           ledger_path: str = "results/loop-stitch-ledger.jsonl") -> LoopStitchResult:
    """Run each selected manifest once; a UI review snapshot is rechecked before execution."""
    root = Path(project_root).resolve()
    selected = _selection(manifests)
    if reviewed is not None and set(reviewed) != set(selected):
        raise ValueError("review snapshot must cover exactly the selected manifests")
    rel = Path(ledger_path)
    if rel.is_absolute() or ".." in rel.parts or not rel.name:
        raise ValueError("ledger path must remain inside the project")
    ledger_file = root / rel
    for path in (ledger_file, ledger_file.with_suffix(ledger_file.suffix + ".lock"),
                 ledger_file.with_suffix(ledger_file.suffix + ".ckpt")):
        if not path.resolve().is_relative_to(root):
            raise ValueError("ledger path must remain inside the project")
    ledger_file.parent.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(ledger_file)
    agents, required = [], []
    # Refuse a stale reviewed batch before launching even an unchanged
    # independent command. Every agent rechecks again at actual dispatch.
    if reviewed is not None:
        drift = []
        for item in selected:
            try:
                if inspect_manifest(root, item) != reviewed[item]:
                    drift.append(item)
            except (OSError, ValueError, RuntimeError):
                drift.append(item)
        if drift:
            class StaleReviewAgent:
                def __init__(self, rel):
                    self.task = AgentTask("review:" + rel)
                def execute(self, context):
                    return AgentReport(self.task.agent_id, AgentStatus.BLOCKED,
                        findings=("reviewed batch changed; review again: " + ", ".join(drift),))
            return LoopStitchCoordinator().run(
                [StaleReviewAgent(rel) for rel in selected], policy=LoopPolicy(max_iterations=1),
                ledger=ledger)
    for item in selected:
        expected = reviewed[item] if reviewed is not None else None
        try:
            spec = inspect_manifest(root, item)
        except Exception:
            agents.append(ReviewedManifestAgent(root, item, expected))
            continue
        if spec["kind"] == "formal":
            agents.append(SymbiYosysManifestAgent(root, item, expected))
            required.append("formal:" + item)
        else:
            agents.append(ReviewedManifestAgent(root, item, expected))
            required.append("manifest:" + item)
    return LoopStitchCoordinator().run(
        agents, context={"project_root": str(root), "execution_mode": "reviewed_manifest"},
        policy=LoopPolicy(max_iterations=1), required_outputs=tuple(required), ledger=ledger,
    )
