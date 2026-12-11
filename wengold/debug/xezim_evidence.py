"""Import Xezim coverage and waveform artifacts without overstating evidence."""
from __future__ import annotations
import json, re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

class EvidenceError(ValueError): pass

@dataclass(frozen=True)
class CoverageHit:
    scope: str
    group: str
    bin_name: str
    hits: int

@dataclass(frozen=True)
class SignalChange:
    time: int
    identifier: str
    signal: str
    value: str

def _read_json(path: str | Path) -> dict[str, Any]:
    try: value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"cannot read Xezim coverage JSON: {exc}") from exc
    if not isinstance(value, dict): raise EvidenceError("coverage DB root must be an object")
    return value

def import_coverage(path: str | Path) -> dict[str, Any]:
    """Import observed hits only; Xezim omits unhit functional bins."""
    db = _read_json(path); groups = db.get("covergroups", []); assertions = db.get("assertions", [])
    if not isinstance(groups, list) or not isinstance(assertions, list):
        raise EvidenceError("covergroups and assertions must be arrays")
    hits = []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("bins", {}), dict):
            raise EvidenceError("invalid covergroup entry")
        for name, count in group.get("bins", {}).items():
            if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                raise EvidenceError(f"invalid hit count for {group.get(chr(110)+chr(97)+chr(109)+chr(101))}.{name}")
            hits.append(asdict(CoverageHit(str(group.get("scope", "")), str(group.get("name", "<unnamed>")), str(name), count)))
    if any(not isinstance(row, dict) for row in assertions): raise EvidenceError("invalid assertion entry")
    code = db.get("code_coverage")
    if code is not None and not isinstance(code, dict): raise EvidenceError("code_coverage must be an object")
    return {"source": str(Path(path)), "sim_time": db.get("sim_time"),
            "functional_observed_bins": hits, "functional_hit_count": sum(x["hits"] for x in hits),
            "functional_bin_universe": "not present in Xezim DB; import a reviewed bin model for closure",
            "assertions": assertions, "assertion_pass_total": int(db.get("assertion_pass_total", 0)),
            "assertion_fail_total": int(db.get("assertion_fail_total", 0)), "code_coverage": code,
            "coverage_percent": None, "evidence_status": "imported_observed_data_not_signoff"}

_VAR = re.compile(r"^\\s*\\$var\\s+\\S+\\s+(\\d+)\\s+(\\S+)\\s+(.+?)\\s+\\$end", re.M)
_TS = re.compile(r"^\\s*\\$timescale\\s+(.*?)\\s+\\$end", re.M | re.S)

def parse_vcd(path: str | Path, *, max_changes: int = 2_000_000) -> dict[str, Any]:
    try: raw = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc: raise EvidenceError(f"cannot read VCD: {exc}") from exc
    ids = {m.group(2): (m.group(3), int(m.group(1))) for m in _VAR.finditer(raw)}
    if not ids: raise EvidenceError("VCD contains no supported $var declarations")
    changes = []; now = 0; active = False
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("$enddefinitions"): active = True; continue
        if not active or not line or line.startswith("$"): continue
        if line.startswith("#"):
            try: now = int(line[1:])
            except ValueError as exc: raise EvidenceError(f"invalid VCD timestamp: {line}") from exc
            continue
        if line[0] in "bB":
            parts = line[1:].split()
            if len(parts) != 2: continue
            value, ident = parts[0].lower(), parts[1]
        elif line[0] in "01xXzZ": value, ident = line[0].lower(), line[1:]
        else: continue
        if ident not in ids: continue
        name, width = ids[ident]
        if not re.fullmatch(r"[01xz]+", value): raise EvidenceError(f"invalid VCD value for {ident}")
        changes.append(asdict(SignalChange(now, ident, name, value[-width:].rjust(width, "0"))))
        if len(changes) > max_changes: raise EvidenceError(f"VCD change limit exceeded ({max_changes})")
    ts = _TS.search(raw)
    return {"source": str(path), "timescale": ts.group(1).strip() if ts else None,
            "signals": [{"identifier": k, "name": v[0], "width": v[1]} for k,v in ids.items()],
            "changes": changes, "change_count": len(changes), "unknown_values_preserved": True,
            "evidence_status": "waveform_observations_not_root_cause"}

def correlate_coverage_waveform(coverage: dict[str, Any], waveform: dict[str, Any], *, window: int = 0) -> dict[str, Any]:
    if window < 0: raise ValueError("window must be non-negative")
    end = int(coverage.get("sim_time") or 0)
    nearby = [x for x in waveform.get("changes", []) if abs(int(x["time"])-end) <= window]
    return {"observations": [{"coverage_bin": b, "nearby_waveform_changes": nearby,
             "relationship": "temporal_proximity_only"} for b in coverage.get("functional_observed_bins", [])],
            "causal_claim": False, "status": "candidate_debug_context"}
