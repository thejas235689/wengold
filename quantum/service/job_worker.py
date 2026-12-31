"""Versioned, bounded JSON transport for isolated local Quantum Studio jobs.

The child never needs Qt. A complete response is atomically published only
after computation, so a terminated worker cannot leave a usable partial result.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields, is_dataclass
import json
from pathlib import Path
import sys
from types import MappingProxyType

from quantum.core.circuit_ir import Circuit

PROTOCOL_VERSION = 1
MAX_REQUEST_BYTES = 2 * 1024 * 1024
MAX_RESPONSE_BYTES = 128 * 1024 * 1024
KINDS = {"simulation", "debug", "replay", "provider"}


class QuantumJobError(RuntimeError):
    """A failed local process job or invalid result envelope."""


def make_request(kind: str, circuit: Circuit, backend: str, *,
                 shots: int = 1024, seed: int = 7, shot: int | None = None) -> dict:
    if kind not in KINDS:
        raise ValueError("unknown quantum job kind")
    return {"version": PROTOCOL_VERSION, "kind": kind, "circuit": circuit.to_dict(),
            "backend": backend, "shots": shots, "seed": seed, "shot": shot}


def _default(value):
    # Unlike asdict, this does not deep-copy all snapshots or immutable mappings.
    if is_dataclass(value):
        return {field.name: getattr(value, field.name) for field in fields(value)}
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError(f"unsupported quantum result value: {type(value).__name__}")


def _read_json(path: Path, limit: int) -> dict:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise QuantumJobError("quantum job document exceeds the transport limit")
    def reject_constant(value):
        raise QuantumJobError(f"non-finite JSON constant: {value}")

    document = json.loads(data, parse_constant=reject_constant)
    if not isinstance(document, dict):
        raise QuantumJobError("quantum job document must be an object")
    return document


def _write_response(path: Path, document: dict) -> None:
    temporary = path.with_suffix(".partial")
    try:
        with temporary.open("wb") as stream:
            total = 0
            encoder = json.JSONEncoder(default=_default, allow_nan=False, separators=(",", ":"))
            for chunk in encoder.iterencode(document):
                payload = chunk.encode("utf-8")
                total += len(payload)
                if total > MAX_RESPONSE_BYTES:
                    raise QuantumJobError("quantum result exceeds the 128 MiB transport limit")
                stream.write(payload)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def execute_request(request: dict):
    if request.get("version") != PROTOCOL_VERSION or request.get("kind") not in KINDS:
        raise QuantumJobError("unsupported quantum job request")
    kind = request["kind"]
    circuit = Circuit.from_dict(request["circuit"])
    if kind == "replay":
        from quantum.service.trajectory import build_shot_trajectory
        return build_shot_trajectory(circuit, seed=request["seed"], shot=request["shot"])
    from quantum.backends import create_backend
    backend = create_backend(request["backend"])
    if kind == "provider":
        from quantum.service.debugger import build_provider_shot
        return build_provider_shot(circuit, backend, seed=request["seed"], shot=request["shot"])
    if kind == "debug":
        from quantum.service.debugger import build_debug_trace
        return build_debug_trace(circuit, backend, seed=request["seed"])
    return backend.run(circuit, shots=request["shots"], seed=request["seed"])


def read_response(path: Path, kind: str):
    """Reconstruct typed UI results; no pickle or executable object transport."""
    response = _read_json(path, MAX_RESPONSE_BYTES)
    if response.get("version") != PROTOCOL_VERSION or response.get("kind") != kind:
        raise QuantumJobError("quantum job response does not match the request")
    if response.get("ok") is not True:
        raise QuantumJobError(str(response.get("error", "quantum job failed")))
    result = response.get("result")
    if not isinstance(result, dict):
        raise QuantumJobError("quantum job returned an invalid result")
    if kind == "simulation":
        from quantum.backends.base import SimulationResult
        value = SimulationResult(**result)
        if value.status != "COMPLETED":
            raise QuantumJobError(f"unexpected simulator result status: {value.status}")
        return value

    # Preserve the immutability and exact public APIs of both local trace types.
    snapshots = []
    for record in result["snapshots"]:
        record = dict(record)
        record["statevector"] = tuple(tuple(pair) for pair in record["statevector"])
        if kind == "replay":
            from quantum.service.trajectory import Measurement, ShotSnapshot
            record["classical_bits"] = tuple(record["classical_bits"])
            record["measurements"] = tuple(Measurement(**event) for event in record["measurements"])
            record["probabilities"] = MappingProxyType(record["probabilities"])
            snapshots.append(ShotSnapshot(**record))
        elif kind in {"debug", "provider"}:
            from quantum.service.debugger import DebugSnapshot
            snapshots.append(DebugSnapshot(**record))
        else:
            raise QuantumJobError("unknown quantum result kind")
    result = dict(result, snapshots=tuple(snapshots))
    if kind == "replay":
        from quantum.service.trajectory import ShotTrajectory
        return ShotTrajectory(**result)
    if kind == "provider":
        from quantum.service.debugger import ProviderShotTrace
        return ProviderShotTrace(**result)
    from quantum.service.debugger import QuantumDebugTrace
    return QuantumDebugTrace(**result)


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        return 2
    request_path, response_path = map(Path, args)
    kind = None
    try:
        request = _read_json(request_path, MAX_REQUEST_BYTES)
        kind = request.get("kind")
        result = execute_request(request)
        _write_response(response_path, {"version": PROTOCOL_VERSION, "kind": kind,
                                       "ok": True, "result": result})
    except Exception as exc:
        # Ensure an oversized or unserializable result is a small, explicit error,
        # not an incomplete success. Startup/OS-level failures may leave no response.
        _write_response(response_path, {"version": PROTOCOL_VERSION, "kind": kind,
                                       "ok": False, "error": (str(exc) or type(exc).__name__)[:8192]})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
