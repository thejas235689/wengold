"""Opt-in package-aware Yosys/slang combinational and bounded sequential SAT.

The real frontend elaborates explicit SystemVerilog package sources. Validate
the synthesized model before SAT; neither imports nor sequential semantics are
approximated by the small in-process parser.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from .rtl_model import UnsupportedConstruct

_MAX_SOURCES = 16
_MAX_BYTES = 2 * 1024 * 1024
_MAX_MODEL_BYTES = 16 * 1024 * 1024
_MAX_PROPERTIES = 16
_MAX_EXPRESSION = 4096
_PROPERTY_SIGNAL = "__wengold_package_sat_property"
_MASK = re.compile(r'//[^\n]*|/\*.*?\*/|"[^"\\]*(?:\\.[^"\\]*)*"', re.S)
_IDENTIFIER = re.compile(r"[A-Za-z_]\w*", re.ASCII)
_EXPR_TOKEN = re.compile(r"(?:[A-Za-z_]\w*|\d+'[bBoOdDhH][0-9a-fA-F_]+|"
                         r"\d+|'[01]|==|!=|<=|>=|<<|>>|&&|\|\||::|"
                         r"[+\-*/%&|^~!<>()\[\]?:{},])", re.ASCII)
_FORBIDDEN = {"module", "endmodule", "package", "endpackage", "assign", "always",
              "initial", "import", "export", "bind", "assert", "assume", "cover",
              "restrict", "wire", "logic", "begin", "end", "reg", "generate",
              "endgenerate", "function", "endfunction", "task", "endtask"}
_SYNC_CELLS = frozenset({"$dff", "$dffe", "$sdff", "$sdffe", "$sdffce"})


@dataclass(frozen=True)
class PackageSatResult:
    top: str
    status: str  # proof / bounded / fail; unsupported or failed tool raises
    detail: str
    evidence: str


@dataclass(frozen=True)
class SequentialConfig:
    clock: str
    reset: str
    active: str
    depth: int

    def validate(self) -> None:
        if (not _IDENTIFIER.fullmatch(self.clock or "") or
                not _IDENTIFIER.fullmatch(self.reset or "") or self.clock == self.reset):
            raise UnsupportedConstruct("bounded package SAT requires distinct named scalar clock and reset inputs")
        if self.active not in {"low", "high"} or not 2 <= self.depth <= 64:
            raise UnsupportedConstruct("bounded package SAT requires explicit --reset-active low/high and depth 2..64")


def _masked(source: str) -> str:
    return _MASK.sub(lambda m: " " * len(m.group()), source)


def _read(path: str) -> str:
    p = Path(path)
    if p.suffix.lower() not in {".sv", ".v"} or not p.is_file():
        raise UnsupportedConstruct(f"expected a SystemVerilog source file: {path}")
    with p.open("rb") as file:
        data = file.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise UnsupportedConstruct("source exceeds the 2 MiB package SAT budget")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UnsupportedConstruct("source is not UTF-8") from exc


def _check_source(source: str) -> str:
    masked = _masked(source)
    if re.search(r"`|\\|\b(?:assert|assume|cover|restrict|bind|initial)\b", masked):
        raise UnsupportedConstruct("package SAT does not support preprocessors, escaped identifiers, bind, initial blocks, or embedded formal properties")
    if re.search(rf"\b{_PROPERTY_SIGNAL}\b", masked):
        raise UnsupportedConstruct("reserved package SAT observation name already exists")
    return masked


def _expression(raw: str) -> str:
    raw = raw.strip()
    wrapped = re.fullmatch(r"assert\s+property\s*\((.*)\)\s*;", raw, re.S)
    if wrapped:
        raw = wrapped.group(1)
    if not raw or len(raw) > _MAX_EXPRESSION or "//" in raw or "/*" in raw:
        raise UnsupportedConstruct("property expression is empty, too long or contains comments")
    pos = 0
    while pos < len(raw):
        if raw[pos].isspace():
            pos += 1
            continue
        match = _EXPR_TOKEN.match(raw, pos)
        if not match or match.group() in _FORBIDDEN | {_PROPERTY_SIGNAL}:
            raise UnsupportedConstruct("package SAT accepts an expression only, not HDL statements or temporal SVA")
        pos = match.end()
    return raw


def _yosys_command() -> list[str]:
    """Support actual modern built-in read_slang and older loaded plugin."""
    exe = shutil.which("yosys")
    if not exe:
        raise UnsupportedConstruct("Yosys with slang support is required (help read_slang)")
    for command in ([exe], [exe, "-m", "slang"]):
        try:
            probe = subprocess.run([*command, "-p", "help read_slang"],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if probe.returncode == 0 and "read_slang [options]" in probe.stdout:
            return command
    raise UnsupportedConstruct("Yosys does not provide the read_slang SystemVerilog frontend")


def _run(command, root: Path, script: str, deadline: float, stage: str) -> str:
    remaining = deadline-time.monotonic()
    if remaining <= 0:
        raise UnsupportedConstruct(f"package SAT timed out before {stage}; no proof")
    try:
        with (root / f"{stage}.log").open("w+b") as log:
            proc = subprocess.run([*command, "-p", script], cwd=root,
                                  stdout=log, stderr=subprocess.STDOUT,
                                  timeout=remaining, check=False)
            log.seek(0, 2)
            size = log.tell()
            log.seek(max(0, size-64*1024))
            evidence = log.read().decode("utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        raise UnsupportedConstruct(f"package SAT timed out during {stage}; no proof") from exc
    except OSError as exc:
        raise UnsupportedConstruct(f"unable to execute Yosys/slang: {exc}") from exc
    if proc.returncode:
        raise UnsupportedConstruct(f"Yosys/slang refused {stage} (exit {proc.returncode}):\n{evidence[-3000:]}")
    return evidence


def _state_like(cell_type: str) -> bool:
    return bool(re.search(r"dff|latch|(^|_)sr($|_)|mem|^\$ff", cell_type.lower()))


def _validate_model(path: Path, top: str, sequential: SequentialConfig | None) -> None:
    """Require a supported flattened netlist and actual input-clock cell wiring.

    A blackbox or unsupported SAT cell is refused by the subsequent SAT command.
    The explicit X/Z check is needed because slang can materialize an undriven
    original signal as constant X, which connectivity check alone won't flag.
    """
    try:
        if path.stat().st_size > _MAX_MODEL_BYTES:
            raise ValueError("serialized SAT model exceeds 16 MiB")
        modules = json.loads(path.read_text())["modules"]
        if set(modules) != {top}:
            raise ValueError("expected one flattened synthesized top module")
        module = modules[top]
        groups = [entry["bits"] for key in ("ports", "netnames")
                  for entry in module[key].values()]
        groups += [bits for cell in module["cells"].values()
                   for bits in cell["connections"].values()]
        if any(bit in ("x", "z") for bits in groups for bit in bits):
            raise ValueError("elaborated model contains X/Z or undriven bits")
        state_cells = [cell for cell in module["cells"].values() if _state_like(cell["type"])]
        if sequential is None:
            if state_cells:
                raise ValueError("sequential model is outside combinational package SAT; use yosys-slang-bmc")
            return
        if not state_cells:
            raise ValueError("bounded package SAT requires retained synchronous sequential cells")
        if any("init" in net.get("attributes", {}) for net in module["netnames"].values()):
            raise ValueError("bounded package SAT refuses explicit initialized state; start state must be arbitrary defined bits")
        ports = module["ports"]
        def scalar_input(name):
            entry = ports[name]
            if entry["direction"] != "input" or len(entry["bits"]) != 1 or type(entry["bits"][0]) is not int:
                raise ValueError(f"{name} must be a defined scalar input")
            return entry["bits"][0]
        clock = scalar_input(sequential.clock)
        reset = scalar_input(sequential.reset)
        if clock == reset:
            raise ValueError("clock and reset inputs alias")
        # SAT unrolls one synchronous edge each frame. A clock used as ordinary
        # data or a generated/negative/multi-domain clock would invalidate that
        # contract, so reject instead of approximating.
        for name, entry in ports.items():
            if name != sequential.clock and clock in entry["bits"]:
                raise ValueError("clock is aliased to a data port")
        if clock in module["netnames"][_PROPERTY_SIGNAL]["bits"]:
            raise ValueError("property uses the clock as data")
        for cell in module["cells"].values():
            kind = cell["type"]
            connections = cell["connections"]
            if _state_like(kind):
                if kind not in _SYNC_CELLS:
                    raise ValueError(f"asynchronous, latch, memory or unsupported state cell {kind}")
                if connections.get("CLK") != [clock] or int(cell["parameters"]["CLK_POLARITY"], 2) != 1:
                    raise ValueError("all retained sequential cells must use the specified direct positive-edge clock")
            for port, bits in connections.items():
                if clock in bits and not (kind in _SYNC_CELLS and port == "CLK"):
                    raise ValueError("clock is used as ordinary data or generated clock")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise UnsupportedConstruct(f"package SAT model refused: {exc}") from exc


def prove_package(file: str, packages: list[str], properties: list[str], *,
                  timeout: int = 30, sequential: SequentialConfig | None = None) -> list[PackageSatResult]:
    """Prove each state predicate on the synthesized actual package model.

    Combinational: all defined inputs. Sequential: one synchronous reset frame,
    then depth-1 post-reset frames (unconstrained defined input/state values
    except explicit reset schedule); no temporal or unbounded proof claim.
    """
    if not 1 <= len(properties) <= _MAX_PROPERTIES:
        raise UnsupportedConstruct("package SAT requires 1..16 properties")
    if len(packages) > _MAX_SOURCES-1 or not 1 <= timeout <= 120:
        raise UnsupportedConstruct("package SAT supports up to 16 sources and a 1..120 second per-property timeout")
    if sequential is not None:
        sequential.validate()
    source = _read(file)
    package_sources = [_read(path) for path in packages]
    if sum(len(s.encode("utf-8")) for s in [source, *package_sources]) > _MAX_BYTES:
        raise UnsupportedConstruct("combined sources exceed the 2 MiB package SAT budget")
    masked = _check_source(source)
    begins = list(re.finditer(r"\bmodule\s+([A-Za-z_]\w*)\b", masked, re.ASCII))
    ends = list(re.finditer(r"\bendmodule\b", masked))
    if len(begins) != 1 or len(ends) != 1 or begins[0].end() >= ends[0].start():
        raise UnsupportedConstruct("package SAT requires exactly one named top module in the design file")
    top = begins[0].group(1)
    for text in package_sources:
        masked_package = _check_source(text)
        if not re.search(r"\bpackage\b", masked_package) or re.search(r"\b(?:module|interface|program|primitive)\b", masked_package):
            raise UnsupportedConstruct("--source accepts explicit package files only")
    expressions = [_expression(raw) for raw in properties]
    command = _yosys_command()
    out = []
    with tempfile.TemporaryDirectory(prefix="wengold-package-sat-") as directory:
        root = Path(directory)
        names = []
        for index, text in enumerate(package_sources):
            name = f"package_{index}.sv"
            (root / name).write_text(text, encoding="utf-8")
            names.append(name)
        for expr in expressions:
            deadline = time.monotonic()+timeout
            at = ends[0].start()
            # Double logical negation observes truth, not the LSB of a
            # multi-bit expression. The actual SV frontend resolves its width.
            design = source[:at] + f"\n(* keep *) wire {_PROPERTY_SIGNAL} = !(!({expr}));\n" + source[at:]
            (root / "design.sv").write_text(design, encoding="utf-8")
            model_path = root / "model.json"
            model_path.unlink(missing_ok=True)
            _run(command, root,
                 f"read_slang --top {top} {' '.join(names)} design.sv; "
                 f"prep -top {top}; flatten; check -assert; "
                 f"select -assert-count 1 w:{_PROPERTY_SIGNAL}; write_json model.json",
                 deadline, "elaboration")
            _validate_model(model_path, top, sequential)
            prefix = f"read_json model.json; hierarchy -check -top {top}; select -module {top}; "
            sat = "sat -enable_undef -set-def-inputs"
            if sequential is not None:
                asserted = int(sequential.active == "high")
                schedule = f" -set-at 1 {sequential.reset} {asserted}"
                schedule += "".join(f" -set-at {i} {sequential.reset} {1-asserted}"
                                    for i in range(2, sequential.depth+1))
                sat += f" -seq {sequential.depth} -set-init-def -prove-skip 1" + schedule
            evidence = _run(command, root,
                            prefix + sat + f" -prove {_PROPERTY_SIGNAL} 1 -show-ports",
                            deadline, "sat")
            success = evidence.count("SAT proof finished - no model found: SUCCESS!")
            # Yosys sequential SAT prints an extra prefix 'SAT proof finished'
            # on modern and older builds; keep exact terminal status markers.
            failure = evidence.count("SAT proof finished - model found: FAIL!")
            if success + failure != 1:
                raise UnsupportedConstruct("Yosys returned no unambiguous SAT proof result")
            if sequential:
                detail = (f"bounded: no counterexample across {sequential.depth-1} post-reset frames"
                          if success else f"bounded counterexample within {sequential.depth-1} post-reset frames")
                detail += f" ({sequential.reset} active-{sequential.active}, {sequential.clock} posedge)"
                status = "bounded" if success else "fail"
            else:
                detail = "exhaustive combinational SAT over defined inputs" if success else "combinational counterexample"
                status = "proof" if success else "fail"
            out.append(PackageSatResult(top, status, detail,
                       evidence[evidence.rfind("SAT proof finished"):][-5000:]))
    return out
