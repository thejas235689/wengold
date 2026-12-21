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
                raise EvidenceError(f"invalid hit count for {group.get('name', '<unnamed>')}.{name}")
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

_VAR = re.compile(r"^\s*\$var\s+\S+\s+(\d+)\s+(\S+)\s+(.+?)\s+\$end", re.M)
_TS = re.compile(r"^\s*\$timescale\s+(.*?)\s+\$end", re.M | re.S)

def parse_vcd(path: str | Path, *, max_changes: int = 250_000) -> dict[str, Any]:
    if max_changes < 1:
        raise EvidenceError("VCD change limit must be positive")
    max_bytes = 64 * 1024 * 1024
    try:
        with Path(path).open("rb") as stream:
            data = stream.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise EvidenceError("VCD exceeds the 64 MiB import limit")
        raw = data.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise EvidenceError(f"cannot read VCD: {exc}") from exc
    if "$enddefinitions" not in raw:
        raise EvidenceError("VCD header has no enddefinitions directive")
    header = raw.split("$enddefinitions", 1)[0]
    ids = {m.group(2): (m.group(3), int(m.group(1))) for m in _VAR.finditer(header)}
    if any(width < 1 or width > 65_536 for _, width in ids.values()):
        raise EvidenceError("VCD signal width is outside the supported range")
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
        if len(value) > width:
            raise EvidenceError(f"VCD value exceeds declared width for {ident}")
        if len(changes) >= max_changes:
            raise EvidenceError(f"VCD change limit exceeded ({max_changes})")
        fill = value[0] if value[0] in "xz" else "0"
        changes.append(asdict(SignalChange(now, ident, name, value.rjust(width, fill))))
    ts = _TS.search(header)
    return {"source": str(path), "timescale": ts.group(1).strip() if ts else None,
            "signals": [{"identifier": k, "name": v[0], "width": v[1]} for k,v in ids.items()],
            "changes": changes, "change_count": len(changes), "unknown_values_preserved": True,
            "evidence_status": "waveform_observations_not_root_cause"}

def correlate_coverage_waveform(coverage: dict[str, Any], waveform: dict[str, Any], *, window: int = 0) -> dict[str, Any]:
    if window < 0: raise ValueError("window must be non-negative")
    end = coverage.get("sim_time")
    # Xezim coverage gives aggregate counts and end time, not bin hit times;
    # units may also differ when artifacts come from separate runs. No automatic
    # coverage-to-waveform link is implied by this optional run-end context.
    nearby = ([x for x in waveform.get("changes", []) if abs(int(x["time"]) - end) <= window]
              if type(end) is int and end >= 0 else [])
    return {"observations": [{"coverage_bin": b, "relationship": "aggregate_count_only"}
                             for b in coverage.get("functional_observed_bins", [])],
            "waveform_context": {"anchor": "coverage_run_end", "time": end,
                                 "time_units_confirmed": False, "changes": nearby},
            "causal_claim": False, "status": "candidate_debug_context"}
