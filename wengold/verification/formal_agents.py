"""Proof-aware SymbiYosys adapter with exact review and evidence checks."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from ..eda_flows import execute_manifest, inspect_manifest
from ..tools.outcome import ToolOutcome, parse_sby_status
from .orchestration import AgentReport, AgentStatus, AgentTask


def _actual_sby_mode(root: Path, spec: dict) -> str | None:
    """Require a single unambiguous .sby config included in the inspected inputs."""
    candidates = [arg for arg in spec.get("argv", []) if isinstance(arg, str) and arg.endswith(".sby")]
    if len(candidates) != 1:
        return None
    sby_path = (root / candidates[0]).resolve()
    if not sby_path.is_relative_to(root) or not sby_path.is_file():
        return None
    try:
        with sby_path.open("rb") as stream:
            raw = stream.read(64_001)
        if len(raw) > 64_000:
            return None
        digest = hashlib.sha256(raw).hexdigest()
        matching = [value for name, value in spec.get("inputs_sha256", {}).items()
                    if (root / name).resolve() == sby_path]
        if matching != [digest]:
            return None
        source = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    options = re.findall(r"(?ims)^\s*\[options\]\s*(.*?)(?=^\s*\[|\Z)", source)
    if len(options) != 1:
        return None
    modes = re.findall(r"(?im)^\s*mode\s+([A-Za-z_]+)\s*(?:#.*)?$", options[0])
    return modes[0].lower() if len(modes) == 1 else None


class SymbiYosysManifestAgent:
    def __init__(self, project_root: str | Path, manifest_rel: str,
                 reviewed: dict | None = None) -> None:
        self.project_root = Path(project_root).resolve()
        self.manifest_rel = manifest_rel
        self.reviewed = reviewed
        self.task = AgentTask("formal:" + manifest_rel)

    def execute(self, context) -> AgentReport:
        try:
            spec = inspect_manifest(self.project_root, self.manifest_rel)
            if self.reviewed is not None and spec != self.reviewed:
                raise RuntimeError("reviewed manifest or its input/executable changed; review again")
            path = (self.project_root / self.manifest_rel).resolve()
            if not path.is_relative_to(self.project_root):
                raise ValueError("manifest escapes project directory")
            with path.open("rb") as stream:
                raw = stream.read(64_001)
            if len(raw) > 64_000:
                raise ValueError("manifest too large")
            if hashlib.sha256(raw).hexdigest() != spec["manifest_sha256"]:
                raise RuntimeError("manifest changed after inspection; review again")
            data = json.loads(raw)
        except RuntimeError as exc:
            return AgentReport(self.task.agent_id, AgentStatus.BLOCKED, findings=(str(exc),))
        except (OSError, ValueError, KeyError) as exc:
            return AgentReport(self.task.agent_id, AgentStatus.ERROR,
                               findings=(f"{type(exc).__name__}: {exc}",))

        if spec["kind"] != "formal":
            return AgentReport(self.task.agent_id, AgentStatus.BLOCKED,
                               findings=("formal agent requires kind='formal'",))
        if data.get("engine") != "symbiyosys" or Path(spec["executable"]).name not in ("sby", "sby.py"):
            return AgentReport(self.task.agent_id, AgentStatus.BLOCKED,
                               findings=("declare engine='symbiyosys' and review an sby executable",))
        declared_mode = data.get("proof_mode")
        actual_mode = _actual_sby_mode(self.project_root, spec)
        if declared_mode != "prove" or actual_mode != "prove":
            return AgentReport(self.task.agent_id, AgentStatus.BLOCKED,
                findings=(f"unbounded proof required; declared proof_mode={declared_mode!r}, "
                          f"actual .sby [options] mode={actual_mode!r}; BMC/cover or ambiguous/undeclared config cannot qualify",))
        if not spec["artifacts_expected"]:
            return AgentReport(self.task.agent_id, AgentStatus.BLOCKED,
                               findings=("formal manifest must declare fresh proof artifacts",))

        try:
            result = execute_manifest(self.project_root, self.manifest_rel, reviewed=spec)
        except RuntimeError as exc:
            return AgentReport(self.task.agent_id, AgentStatus.BLOCKED, findings=(str(exc),))
        except (OSError, ValueError) as exc:
            return AgentReport(self.task.agent_id, AgentStatus.ERROR, findings=(str(exc),))
        parsed = parse_sby_status(result.get("log", ""))
        common = (f"SBY status={parsed.value if parsed else 'unparsed'}; "
                  f"execution={result.get('status')}; exit_code={result.get('exit_code')}; "
                  f"missing={result.get('missing_artifacts', [])}; stale={result.get('stale_artifacts', [])}")
        evidence = tuple(sorted(result.get("artifacts_sha256", {}).keys()))
        if (result.get("ok") is True and result.get("exit_code") == 0 and
                parsed is ToolOutcome.PASS and result.get("input_unchanged") is True
                and evidence and set(spec["artifacts_expected"]).issubset(evidence)):
            return AgentReport(self.task.agent_id, AgentStatus.PASS,
                outputs={"formal:" + self.manifest_rel: {
                    "status": "symbiyosys_proof_pass", "proof_mode": "prove",
                    "engine": "symbiyosys", "manifest": self.manifest_rel,
                    "manifest_sha256": spec["manifest_sha256"],
                    "inputs_sha256": result.get("inputs_sha256", {}),
                    "artifacts_sha256": result.get("artifacts_sha256", {}),
                    "qualification": "parsed SBY PASS in declared prove mode; engineer signoff still required",
                }}, findings=(common,), evidence_refs=evidence)
        if result.get("input_unchanged") is not True:
            status = AgentStatus.INCONCLUSIVE
        elif parsed is ToolOutcome.FAIL and result.get("exit_code") is not None:
            status = AgentStatus.FAIL
        elif result.get("status") == "tool_unavailable":
            status = AgentStatus.BLOCKED
        elif parsed is ToolOutcome.ERROR:
            status = AgentStatus.ERROR
        else:
            status = AgentStatus.INCONCLUSIVE
        return AgentReport(self.task.agent_id, status, findings=(common,), evidence_refs=evidence)
