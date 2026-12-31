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


def _run_metadata_error(run: Any) -> str | None:
    """Validate the execution metadata identically at creation and verification."""
    if not isinstance(run, dict):
        return "missing or malformed run metadata"
    for field in ("run_id", "tool"):
        if not isinstance(run.get(field), str) or not run[field].strip():
            return f"{field} is required"
    command = run.get("command")
    if not isinstance(command, list) or not all(isinstance(x, str) for x in command):
        return "command must be a list of strings"
    outcome = run.get("outcome")
    if not isinstance(outcome, str) or outcome not in OUTCOMES:
        return "missing or invalid run outcome"
    if "exit_code" not in run:
        return "run exit_code must be explicitly recorded (integer or null)"
    exit_code = run["exit_code"]
    if exit_code is not None and type(exit_code) is not int:
        return "exit_code must be an integer or null"
    if outcome == "not_run" and exit_code is not None:
        return "NOT_RUN evidence cannot have an exit_code"
    if outcome == "passed" and exit_code != 0:
        return "passed outcome requires exit_code 0"
    if outcome == "failed" and (exit_code is None or exit_code == 0):
        return "failed outcome requires a nonzero exit_code"
    if outcome == "tool_missing" and exit_code is not None:
        return "tool_missing outcome cannot have an exit_code"
    seed = run.get("seed")
    if seed is not None and type(seed) is not int:
        return "seed must be an integer or null"
    for field in ("tool_version", "source_revision", "environment_fingerprint"):
        value = run.get(field)
        if value is not None and not isinstance(value, str):
            return f"{field} must be a string or null"
    return None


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
    run = {
        "run_id": run_id, "tool": tool, "tool_version": tool_version,
        "command": command, "outcome": outcome, "exit_code": exit_code,
        "seed": seed, "source_revision": source_revision,
        "environment_fingerprint": environment_fingerprint,
    }
    error = _run_metadata_error(run)
    if error:
        raise ValueError(error)
    run["command"] = list(command)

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
        "run": run,
        "artifacts": entries,
    }


def verify_envelope(project_root: str | Path, envelope: dict[str, Any]) -> dict[str, Any]:
    """Re-hash every referenced artifact and report integrity separately from outcome."""
    issues: list[str] = []
    if not isinstance(envelope, dict) or envelope.get("schema_version") != SCHEMA_VERSION:
        return {"ok": False, "issues": ["unsupported or malformed evidence envelope"], "checked": 0}
    run = envelope.get("run")
    error = _run_metadata_error(run)
    if error:
        return {"ok": False, "issues": [error], "checked": 0}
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
        except (OSError, RuntimeError, ValueError) as exc:
            issues.append(f"{label}: {exc}")
            continue
        if rel in seen:
            issues.append(f"{label}: duplicate artifact path: {rel}")
            continue
        seen.add(rel)
        try:
            actual = sha256_file(path)
            actual_size = path.stat().st_size
        except OSError as exc:
            issues.append(f"{label}: unable to read artifact: {exc}")
            continue
        checked += 1
        if actual != digest:
            issues.append(f"{label}: digest mismatch for {rel}")
        size = entry.get("size_bytes")
        if type(size) is not int or size != actual_size:
            issues.append(f"{label}: size mismatch for {rel}")

    return {
        "ok": not issues,
        "issues": issues,
        "checked": checked,
        "execution_outcome": run["outcome"],
        "execution_succeeded": not issues and run["outcome"] == "passed",
        "note": ("Outcome is the recorded declaration, not an execution attestation. "
                 "Integrity verification does not establish technical correctness or claim acceptance."),
    }


def record_envelope(ledger: Any, envelope: dict[str, Any]) -> dict[str, Any]:
    """Append the immutable envelope to an existing WENGOLD Ledger instance."""
    if not callable(getattr(ledger, "append", None)):
        raise TypeError("ledger must provide append(kind, payload)")
    return ledger.append("evidence_envelope", envelope)
