"""Full-strength, project-local evidence integrity envelopes.

The existing ledger protects its own records. This module fingerprints the files
referenced by a verification run and validates that those files still match.
It deliberately does not infer that a file proves a successful tool execution.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0"
OUTCOMES = {"not_run", "passed", "failed", "timed_out", "crashed", "tool_missing"}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def sha256_file(path: Path) -> str:
    """Return the complete SHA-256 digest of a file, streamed in bounded chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _project_file(root: Path, relative: Any) -> tuple[str, Path]:
    if not isinstance(relative, str) or not relative.strip():
        raise ValueError("artifact path must be a non-empty project-relative string")
    candidate_rel = Path(relative)
    if candidate_rel.is_absolute():
        raise ValueError(f"absolute artifact path is not allowed: {relative}")
    root_real = root.resolve()
    candidate = (root_real / candidate_rel).resolve(strict=True)
    if not candidate.is_relative_to(root_real):
        raise ValueError(f"artifact path escapes project root: {relative}")
    if not candidate.is_file():
        raise ValueError(f"artifact is not a regular file: {relative}")
    return candidate.relative_to(root_real).as_posix(), candidate


def create_envelope(
    project_root: str | Path,
    *,
    run_id: str,
    tool: str,
    command: list[str],
    outcome: str,
    artifacts: list[str],
    tool_version: str | None = None,
    exit_code: int | None = None,
    seed: int | None = None,
    source_revision: str | None = None,
    environment_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Create a deterministic file manifest for one actual or explicitly NOT_RUN run.

    Callers must supply the observed outcome; this function never executes a tool.
    """
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id is required")
    if not isinstance(tool, str) or not tool.strip():
        raise ValueError("tool is required")
    if not isinstance(command, list) or not all(isinstance(x, str) for x in command):
        raise ValueError("command must be a list of strings")
    if outcome not in OUTCOMES:
        raise ValueError(f"unsupported execution outcome: {outcome}")
    if outcome == "not_run" and exit_code is not None:
        raise ValueError("NOT_RUN evidence cannot have an exit_code")
    if outcome in {"passed", "failed"} and exit_code is None:
        raise ValueError(f"{outcome} outcome requires an observed exit_code")
    if outcome == "passed" and exit_code != 0:
        raise ValueError("passed outcome requires exit_code 0")
    if outcome == "failed" and exit_code == 0:
        raise ValueError("failed outcome requires a nonzero exit_code")
    if outcome in {"not_run", "tool_missing"} and exit_code is not None:
        raise ValueError(f"{outcome} outcome cannot have an exit_code")
    if exit_code is not None and type(exit_code) is not int:
        raise ValueError("exit_code must be an integer or null")
    if seed is not None and type(seed) is not int:
        raise ValueError("seed must be an integer or null")

    root = Path(project_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("project_root must be a directory")
    if not isinstance(artifacts, list) or not artifacts:
        raise ValueError("at least one artifact path is required")

    seen: set[str] = set()
    entries = []
    for relative in artifacts:
        rel, path = _project_file(root, relative)
        if rel in seen:
            raise ValueError(f"duplicate artifact path: {rel}")
        seen.add(rel)
        entries.append({"path": rel, "sha256": sha256_file(path), "size_bytes": path.stat().st_size})
    entries.sort(key=lambda item: item["path"])

    return {
        "schema_version": SCHEMA_VERSION,
        "run": {
            "run_id": run_id,
            "tool": tool,
            "tool_version": tool_version,
            "command": list(command),
            "outcome": outcome,
            "exit_code": exit_code,
            "seed": seed,
            "source_revision": source_revision,
            "environment_fingerprint": environment_fingerprint,
        },
        "artifacts": entries,
    }


def verify_envelope(project_root: str | Path, envelope: dict[str, Any]) -> dict[str, Any]:
    """Re-hash every referenced artifact and report integrity separately from outcome."""
    issues: list[str] = []
    if not isinstance(envelope, dict) or envelope.get("schema_version") != SCHEMA_VERSION:
        return {"ok": False, "issues": ["unsupported or malformed evidence envelope"], "checked": 0}
    run = envelope.get("run")
    if not isinstance(run, dict) or run.get("outcome") not in OUTCOMES:
        return {"ok": False, "issues": ["missing or invalid run outcome"], "checked": 0}
    outcome, exit_code = run["outcome"], run.get("exit_code")
    if exit_code is not None and type(exit_code) is not int:
        return {"ok": False, "issues": ["run exit_code must be an integer or null"], "checked": 0}
    if outcome == "passed" and exit_code != 0:
        return {"ok": False, "issues": ["passed outcome requires exit_code 0"], "checked": 0}
    if outcome == "failed" and (exit_code is None or exit_code == 0):
        return {"ok": False, "issues": ["failed outcome requires a nonzero exit_code"], "checked": 0}
    if outcome in {"not_run", "tool_missing"} and exit_code is not None:
        return {"ok": False, "issues": [f"{outcome} outcome cannot have an exit_code"], "checked": 0}
    artifacts = envelope.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        return {"ok": False, "issues": ["artifacts must be a non-empty array"], "checked": 0}

    root = Path(project_root).resolve()
    seen: set[str] = set()
    checked = 0
    for index, entry in enumerate(artifacts):
        label = f"artifacts[{index}]"
        if not isinstance(entry, dict):
            issues.append(f"{label}: entry must be an object")
            continue
        relative = entry.get("path")
        digest = entry.get("sha256")
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            issues.append(f"{label}: sha256 must be a full 64-character lowercase digest")
            continue
        try:
            rel, path = _project_file(root, relative)
        except (OSError, ValueError) as exc:
            issues.append(f"{label}: {exc}")
            continue
        if rel in seen:
            issues.append(f"{label}: duplicate artifact path: {rel}")
            continue
        seen.add(rel)
        checked += 1
        actual = sha256_file(path)
        if actual != digest:
            issues.append(f"{label}: digest mismatch for {rel}")
        size = entry.get("size_bytes")
        if type(size) is not int or size != path.stat().st_size:
            issues.append(f"{label}: size mismatch for {rel}")

    return {
        "ok": not issues,
        "issues": issues,
        "checked": checked,
        "execution_outcome": run["outcome"],
        "execution_succeeded": run["outcome"] == "passed",
        "note": "Integrity verification does not establish technical correctness or claim acceptance.",
    }


def record_envelope(ledger: Any, envelope: dict[str, Any]) -> dict[str, Any]:
    """Append the immutable envelope to an existing WENGOLD Ledger instance."""
    if not callable(getattr(ledger, "append", None)):
        raise TypeError("ledger must provide append(kind, payload)")
    return ledger.append("evidence_envelope", envelope)
