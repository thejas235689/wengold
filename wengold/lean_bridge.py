"""Lean 4 command-line bridge for checking user-authored proof files.

This invokes Lean/Lake; it does not generate proofs or treat model-generated
text as trusted. A successful compiler run means Lean accepted the file in the
selected environment. It does not by itself audit user-declared axioms,
external dependencies, or the mathematical appropriateness of a theorem.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

MAX_LEAN_FILE_BYTES = 2 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 60


def _strip_lean_comments_and_strings(source: str) -> str:
    """Remove nested block comments, line comments and quoted strings."""
    out = []
    i = 0
    depth = 0
    in_string = False
    while i < len(source):
        if depth:
            if source.startswith("/-", i):
                depth += 1
                i += 2
            elif source.startswith("-/", i):
                depth -= 1
                i += 2
            else:
                i += 1
            continue
        if in_string:
            if source[i] == "\\":
                i += 2
            elif source[i] == '"':
                in_string = False
                i += 1
            else:
                i += 1
            continue
        if source.startswith("--", i):
            end = source.find("\n", i)
            i = len(source) if end < 0 else end + 1
            out.append(" ")
        elif source.startswith("/-", i):
            depth = 1
            i += 2
            out.append(" ")
        elif source[i] == '"':
            in_string = True
            i += 1
            out.append(" ")
        else:
            out.append(source[i])
            i += 1
    return "".join(out)


def contains_sorry(source: str) -> bool:
    """Return true for a sorry token outside comments and strings."""
    return re.search(r"\bsorry\b", _strip_lean_comments_and_strings(source)) is not None


def check_lean_file(path: str | Path, *, project_root: str | Path | None = None,
                    timeout: int = DEFAULT_TIMEOUT_SECONDS) -> dict:
    """Run Lean directly, or Lake's environment inside a supplied project."""
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
        raise ValueError("timeout must be a positive integer")
    source_path = Path(path).expanduser().resolve()
    if not source_path.is_file():
        raise FileNotFoundError(f"Lean source file not found: {source_path}")
    if source_path.stat().st_size > MAX_LEAN_FILE_BYTES:
        raise ValueError(f"Lean source exceeds {MAX_LEAN_FILE_BYTES} byte limit")
    source = source_path.read_text(encoding="utf-8")
    has_sorry = contains_sorry(source)

    if project_root is None:
        executable = shutil.which("lean")
        if not executable:
            return {
                "status": "LEAN_NOT_INSTALLED",
                "accepted": False,
                "has_sorry": has_sorry,
                "command": None,
                "stdout": "",
                "stderr": "Lean 4 executable not found on PATH.",
            }
        command = [executable, str(source_path)]
        cwd = str(source_path.parent)
    else:
        root = Path(project_root).expanduser().resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Lean project directory not found: {root}")
        executable = shutil.which("lake")
        if not executable:
            return {
                "status": "LAKE_NOT_INSTALLED",
                "accepted": False,
                "has_sorry": has_sorry,
                "command": None,
                "stdout": "",
                "stderr": "Lake executable not found on PATH.",
            }
        command = [executable, "env", "lean", str(source_path)]
        cwd = str(root)

    try:
        completed = subprocess.run(
            command, cwd=cwd, capture_output=True, text=True,
            timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        # TimeoutExpired can hold bytes even when run(text=True) was used.
        def as_text(value):
            return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else (value or "")
        return {
            "status": "LEAN_TIMEOUT",
            "accepted": False,
            "has_sorry": has_sorry,
            "command": command,
            "stdout": as_text(exc.stdout),
            "stderr": as_text(exc.stderr) or f"Lean check exceeded {timeout} seconds.",
        }

    accepted = completed.returncode == 0
    if not accepted:
        status = "LEAN_REJECTED"
    elif has_sorry:
        status = "LEAN_ACCEPTED_BUT_SORRY_PRESENT"
    else:
        status = "LEAN_ACCEPTED_NO_SORRY_TOKEN"
    return {
        "status": status,
        "accepted": accepted,
        "has_sorry": has_sorry,
        "return_code": completed.returncode,
        "command": command,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
        "limitations": [
            "A successful run means Lean accepted the file in this environment.",
            "This tool does not audit declared axioms or imported dependencies.",
            "A no-sorry scan is a guardrail, not a complete proof-dependency audit.",
            "Proof generation is not performed; only user-authored source is checked.",
        ],
    }
