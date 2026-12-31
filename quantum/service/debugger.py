"""Bounded pure-state debugging, exact checkpoints and actual measured provider traces.

Unitary traces use SDK incremental snapshots where available, else prefix
replay. Separate provider-shot capture records collapsed quantum states and
final classical bits. Explicit noise remains outside both pure-state trace modes.
"""
from __future__ import annotations

from dataclasses import dataclass
from collections import OrderedDict
from hashlib import sha256
import json
from math import fsum, isfinite
from threading import RLock
from typing import Any

from quantum.core.circuit_ir import Circuit, NON_UNITARY, NOISE_CHANNELS, Operation, validate_circuit


class QuantumDebugError(ValueError):
    """Raised when a circuit cannot be represented safely as a statevector trace."""


@dataclass(frozen=True)
class DebugSnapshot:
    """State after one circuit boundary; index zero is the initial state."""

    step: int
    operation_id: str | None
    gate: str
    statevector: tuple[tuple[float, float], ...]
    probabilities: dict[str, float]
    execution_time_ms: float | None = None


@dataclass(frozen=True)
class QuantumDebugTrace:
    circuit_id: str
    backend: str
    snapshots: tuple[DebugSnapshot, ...]
    execution_mode: str = "prefix"
    cache_hits: int = 0

    @property
    def num_steps(self) -> int:
        return max(0, len(self.snapshots) - 1)

    def snapshot(self, step: int) -> DebugSnapshot:
        if step < 0 or step >= len(self.snapshots):
            raise IndexError(f"debug step {step} outside 0..{len(self.snapshots) - 1}")
        return self.snapshots[step]


# Cache immutable numeric checkpoints only; both count and conservative
# estimated Python-object footprint are bounded. Interactive child jobs have
# their own cache lifetime (the desktop does not persist it across jobs).
_CACHE_MAX_ENTRIES = 512
_CACHE_MAX_BYTES = 64 * 1024 * 1024
_CACHE = OrderedDict()
_CACHE_LOCK = RLock()
_CACHE_BYTES = _CACHE_HITS = _CACHE_MISSES = _CACHE_EVICTIONS = 0


def clear_debug_checkpoint_cache() -> None:
    global _CACHE_BYTES, _CACHE_HITS, _CACHE_MISSES, _CACHE_EVICTIONS
    with _CACHE_LOCK:
        _CACHE.clear()
        _CACHE_BYTES = _CACHE_HITS = _CACHE_MISSES = _CACHE_EVICTIONS = 0


def debug_checkpoint_cache_info() -> dict[str, int]:
    with _CACHE_LOCK:
        return {"size": len(_CACHE), "max_entries": _CACHE_MAX_ENTRIES,
                "estimated_bytes": _CACHE_BYTES, "max_bytes": _CACHE_MAX_BYTES,
                "hits": _CACHE_HITS, "misses": _CACHE_MISSES, "evictions": _CACHE_EVICTIONS}


def _checkpoint_key(circuit, operations, backend, seed):
    # Stable semantic identity must be explicitly supplied by the adapter;
    # Python object IDs can be recycled and are not safe persistent cache keys.
    identity = getattr(backend, "cache_identity", None)
    if identity is None or seed is None:
        return None
    try:
        payload = json.dumps(
            [type(backend).__module__, type(backend).__qualname__, identity,
             seed, circuit.circuit_id, circuit.num_qubits, circuit.num_clbits,
             circuit.schema_version, circuit.metadata,
             [op.to_dict() for op in operations]], sort_keys=True, allow_nan=False,
            separators=(",", ":")).encode()
    except (TypeError, ValueError):
        return None  # ambiguous or opaque metadata: bypass rather than alias
    return sha256(payload).hexdigest()


def _cache_get(key):
    global _CACHE_HITS, _CACHE_MISSES
    if key is None:
        return None
    with _CACHE_LOCK:
        value = _CACHE.get(key)
        if value is None:
            _CACHE_MISSES += 1
            return None
        _CACHE.move_to_end(key)
        _CACHE_HITS += 1
        return value[0], value[1]


def _cache_put(key, snapshot):
    global _CACHE_BYTES, _CACHE_EVICTIONS
    if key is None:
        return
    # Count both amplitude tuples and per-basis labels/probabilities. The same
    # conservative 320-byte/state entry estimate gates trace memory.
    cost = 1024 + 320 * max(len(snapshot.statevector), len(snapshot.probabilities))
    if cost > _CACHE_MAX_BYTES:
        return
    value = (snapshot.statevector, tuple(sorted(snapshot.probabilities.items())), cost)
    with _CACHE_LOCK:
        previous = _CACHE.pop(key, None)
        if previous is not None:
            _CACHE_BYTES -= previous[2]
        _CACHE[key] = value
        _CACHE_BYTES += cost
        while len(_CACHE) > _CACHE_MAX_ENTRIES or _CACHE_BYTES > _CACHE_MAX_BYTES:
            _, evicted = _CACHE.popitem(last=False)
            _CACHE_BYTES -= evicted[2]
            _CACHE_EVICTIONS += 1


def _debug_budget(circuit, shots=1):
    validate_circuit(circuit)
    if (type(shots) is not int or not 1 <= shots <= 128
            or circuit.num_qubits > 20 or len(circuit.operations) > 256
            or (shots * (len(circuit.operations) + 1) << circuit.num_qubits) * 320
            > 192 * 1024 * 1024):
        raise QuantumDebugError("debug trace exceeds the snapshot/work budget; reduce qubits, gates or shots")


def _snapshot(circuit, step, operation_id, gate, statevector, probabilities, elapsed=None):
    if statevector is None:
        raise QuantumDebugError(f"backend did not return a statevector at step {step}")
    if len(statevector) != 1 << circuit.num_qubits:
        raise QuantumDebugError(f"backend returned incorrect statevector dimension at step {step}")
    values, normalized, norm = _normalized_vector(statevector)
    if abs(norm - 1) > 1e-8:
        raise QuantumDebugError(f"backend returned non-normalized statevector at step {step}")
    canonical = {format(i, f"0{circuit.num_qubits}b"): float(abs(v)**2)
                 for i, v in enumerate(normalized)}
    observed = dict(probabilities if probabilities is not None else canonical)
    if (not observed or observed.keys() - canonical.keys()
            or any(not isfinite(value) or not 0 <= value <= 1 + 1e-8 for value in observed.values())
            or abs(fsum(observed.values()) - 1) > 1e-8
            or any(abs(p - observed.get(k, 0)) > 1e-8 for k, p in canonical.items())):
        raise QuantumDebugError(f"backend probabilities do not match statevector at step {step}")
    return DebugSnapshot(step, operation_id, gate,
                         tuple((float(v.real), float(v.imag)) for v in values),
                         observed, elapsed)


def _result_snapshot(circuit, step, boundary, result):
    if result.statevector is None:
        raise QuantumDebugError(f"backend did not return a statevector at step {step}")
    if result.status != "COMPLETED" or result.counts or result.density_matrix is not None:
        raise QuantumDebugError(f"backend returned a non-statevector result at step {step}")
    return _snapshot(circuit, step, *boundary, result.statevector, result.probabilities,
                     result.execution_time_ms)


def build_debug_trace(circuit: Circuit, backend: Any, *, seed: int | None = 7,
                      use_cache: bool = True) -> QuantumDebugTrace:
    """Capture unitary boundaries with exact bounded cache or real SDK snapshots.

    Qiskit Aer can collect all boundaries in one execution. If an incremental
    trace has only some cached prefixes, its complete single execution is
    repeated; no claim that an SDK restarts from an arbitrary checkpoint.
    """
    _debug_budget(circuit)
    for operation in circuit.operations:
        if operation.gate.upper() in NON_UNITARY:
            raise QuantumDebugError(
                f"{operation.gate.upper()} at operation {operation.id!r} "
                "is not supported by the statevector debugger"
            )
    boundaries = [(None, "INITIAL")] + [(op.id, op.gate.upper()) for op in circuit.operations]
    prefixes = [tuple(circuit.operations[:step]) for step in range(len(boundaries))]
    keys = [_checkpoint_key(circuit, prefix, backend, seed) if use_cache else None
            for prefix in prefixes]
    cached = [_cache_get(key) for key in keys]
    hits = sum(value is not None for value in cached)
    snapshots = []
    incremental = getattr(backend, "run_incremental", None)
    if hits == len(boundaries):
        mode = "cache"
        snapshots = [DebugSnapshot(step, *boundary, cached[step][0], dict(cached[step][1]))
                     for step, boundary in enumerate(boundaries)]
    elif callable(incremental):
        mode = "incremental"
        results = incremental(circuit, seed=seed)
        if len(results) != len(boundaries):
            raise QuantumDebugError("backend returned incorrect incremental snapshot count")
        snapshots = [_result_snapshot(circuit, step, boundary, result)
                     for step, (boundary, result) in enumerate(zip(boundaries, results))]
    else:
        mode = "prefix"
        for step, boundary in enumerate(boundaries):
            if cached[step] is not None:
                vector, probs = cached[step]
                snapshots.append(DebugSnapshot(step, *boundary, vector, dict(probs)))
            else:
                prefix = Circuit(
                    f"{circuit.circuit_id}:debug:{step}", circuit.num_qubits,
                    prefixes[step], circuit.num_clbits, circuit.schema_version,
                    dict(circuit.metadata),
                )
                result = backend.run(prefix, shots=1, seed=seed)
                snapshots.append(_result_snapshot(circuit, step, boundary, result))
    # Do not publish partially validated backend failures to the cache.
    if mode != "cache":
        for key, snapshot in zip(keys, snapshots):
            _cache_put(key, snapshot)
    return QuantumDebugTrace(circuit.circuit_id, getattr(backend, "name", "unknown"),
                             tuple(snapshots), mode, hits if mode != "incremental" else 0)


@dataclass(frozen=True)
class ShotTrajectory:
    """One actual provider shot, with final classical bits only."""
    shot: int  # zero-based index in a requested batch, for prior API compatibility
    classical_bits: str
    snapshots: tuple[DebugSnapshot, ...]
    execution_time_ms: float | None
    metadata: dict[str, Any]


@dataclass(frozen=True)
class QuantumTrajectoryTrace:
    circuit_id: str
    backend: str
    seed: int | None
    trajectories: tuple[ShotTrajectory, ...]

    @property
    def shots(self):
        return len(self.trajectories)


@dataclass(frozen=True)
class ProviderShotTrace:
    """Single selected provider execution, not WENGOLD's ideal replay engine."""
    circuit_id: str
    backend: str
    seed: int
    shot: int  # one-based selection, seed + shot - 1 is sent to the provider
    effective_seed: int
    classical_bits: str
    snapshots: tuple[DebugSnapshot, ...]

    @property
    def num_steps(self):
        return len(self.snapshots) - 1

    def snapshot(self, step):
        if not 0 <= step <= self.num_steps:
            raise IndexError(f"provider shot step {step} outside 0..{self.num_steps}")
        return self.snapshots[step]


def _provider_preflight(circuit, backend, shots):
    _debug_budget(circuit, shots)
    if not any(op.gate.upper() == "MEASURE" for op in circuit.operations):
        raise QuantumDebugError("trajectory debugging requires at least one MEASURE operation")
    if any(op.gate.upper() in NOISE_CHANNELS | {"DELAY"} for op in circuit.operations):
        raise QuantumDebugError("noise channels and DELAY are not supported by provider shot tracing")
    runner = getattr(backend, "run_trajectory", None)
    if not callable(runner):
        raise QuantumDebugError(
            f"backend {getattr(backend, 'name', 'unknown')!r} does not implement shot trajectories"
        )
    return runner


def _one_provider_shot(circuit, runner, effective_seed, shot_index):
    result = runner(circuit, seed=effective_seed)
    boundaries = [(None, "INITIAL")] + [(op.id, op.gate.upper()) for op in circuit.operations]
    if len(result["snapshots"]) != len(boundaries):
        raise QuantumDebugError("backend returned incorrect trajectory boundary count")
    snapshots = []
    for step, (item, boundary) in enumerate(zip(result["snapshots"], boundaries)):
        if (item["step"], item["operation_id"], item["gate"]) != (step, *boundary):
            raise QuantumDebugError("backend returned mismatched trajectory boundary identity")
        snapshots.append(_snapshot(circuit, step, *boundary, item["statevector"], None))
    classical = result["classical_bits"]
    if not isinstance(classical, str) or len(classical) != circuit.num_clbits or set(classical) - {"0", "1"}:
        raise QuantumDebugError("backend returned invalid final classical register")
    return ShotTrajectory(shot_index, classical, tuple(snapshots),
                          result.get("execution_time_ms"), dict(result.get("metadata", {})))


def build_measurement_trajectories(circuit, backend, *, shots=32, seed=7):
    """Independently execute each measured shot; cap aggregate trace workload."""
    runner = _provider_preflight(circuit, backend, shots)
    if seed is not None and (type(seed) is not int or not 0 <= seed <= (1 << 31) - shots):
        raise QuantumDebugError("provider trajectory base seed plus shots exceeds seed range")
    trajectories = tuple(_one_provider_shot(circuit, runner, None if seed is None else seed + i, i)
                         for i in range(shots))
    return QuantumTrajectoryTrace(circuit.circuit_id, getattr(backend, "name", "unknown"),
                                  seed, trajectories)


def build_provider_shot(circuit, backend, *, seed=7, shot=1):
    """Execute only the requested seeded provider shot, not preceding shots."""
    runner = _provider_preflight(circuit, backend, 1)
    if (type(seed) is not int or type(shot) is not int or not 1 <= shot <= 1_000_000
            or not 0 <= seed <= (1 << 31) - shot):
        raise QuantumDebugError("provider shot/seed selection exceeds the supported range")
    effective_seed = seed + shot - 1
    trace = _one_provider_shot(circuit, runner, effective_seed, shot - 1)
    return ProviderShotTrace(circuit.circuit_id, getattr(backend, "name", "unknown"),
                             seed, shot, effective_seed, trace.classical_bits, trace.snapshots)


@dataclass(frozen=True)
class AmplitudeRow:
    basis_state: str
    real: float
    imag: float
    magnitude: float
    phase_radians: float | None
    probability: float


@dataclass(frozen=True)
class StatevectorComparison:
    fidelity: float
    global_phase_radians: float | None
    reference_norm: float
    candidate_norm: float
    dimension: int


def _complex_amplitude(value: Any) -> complex:
    """Accept complex amplitudes or backend [real, imag] pairs."""
    from math import isfinite
    try:
        if isinstance(value, (tuple, list)):
            if len(value) != 2:
                raise ValueError("expected a [real, imaginary] pair")
            result = complex(float(value[0]), float(value[1]))
        else:
            result = complex(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise QuantumDebugError("invalid statevector amplitude") from exc
    if not (isfinite(result.real) and isfinite(result.imag)):
        raise QuantumDebugError("statevector contains a non-finite amplitude")
    return result


def _normalized_vector(statevector):
    from math import fsum, isfinite, sqrt
    values = tuple(_complex_amplitude(value) for value in statevector)
    n = len(values)
    if n < 2 or n & (n - 1) or n > 1 << 20:
        raise QuantumDebugError("statevector dimension must be 2^n for 1..20 qubits")
    # Scale first so normalizing very small or very large finite amplitudes
    # cannot overflow or divide by a squared norm that underflowed to zero.
    scale = max(max(abs(v.real), abs(v.imag)) for v in values)
    if scale == 0:
        raise QuantumDebugError("statevector has zero or invalid norm")
    unit_scale = sqrt(fsum((v.real/scale)**2 + (v.imag/scale)**2 for v in values))
    norm = scale * unit_scale
    if not isfinite(norm) or norm <= 0:
        raise QuantumDebugError("statevector has zero or invalid norm")
    normalized = tuple(complex((v.real/scale)/unit_scale, (v.imag/scale)/unit_scale)
                       for v in values)
    return values, normalized, norm


def inspect_amplitudes(statevector, *, threshold: float = 0.0,
                       limit: int | None = None) -> tuple[tuple[AmplitudeRow, ...], float]:
    """Return rows and true input norm, with optional top-probability row budget.

    Probability is normalized; magnitude is the original amplitude magnitude.
    A zero amplitude has undefined phase. With a limit, rows are ranked by
    decreasing probability and stable basis-index order on ties.
    """
    from heapq import nlargest
    from math import atan2, isfinite
    if not isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError("threshold must be a finite probability in [0, 1]")
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("limit must be a positive integer")
    values, normalized, norm = _normalized_vector(statevector)
    width = (len(values) - 1).bit_length()
    entries = ((i, abs(v)**2) for i, v in enumerate(normalized))
    entries = ((i, p) for i, p in entries if p >= threshold)
    selected = entries if limit is None else nlargest(limit, entries, key=lambda item: (item[1], -item[0]))
    return tuple(AmplitudeRow(
        basis_state=format(i, f"0{width}b"), real=values[i].real, imag=values[i].imag,
        magnitude=abs(values[i]), phase_radians=atan2(values[i].imag, values[i].real) if values[i] else None,
        probability=p,
    ) for i, p in selected), norm


def amplitude_rows(statevector, *, threshold: float = 0.0,
                   limit: int | None = None) -> tuple[AmplitudeRow, ...]:
    """Return basis-indexed amplitude details; q0 is least significant."""
    return inspect_amplitudes(statevector, threshold=threshold, limit=limit)[0]


def compare_statevectors(reference, candidate) -> StatevectorComparison:
    """Squared normalized overlap, independent of common global phase.

    The phase of <reference|candidate> is meaningful as a relative global
    phase only for phase-equivalent states; it is undefined for zero overlap.
    """
    from math import atan2, fsum
    reference, candidate = tuple(reference), tuple(candidate)
    if len(reference) != len(candidate):
        raise QuantumDebugError(f"statevector dimensions differ: {len(reference)} != {len(candidate)}")
    _, ref, ref_norm = _normalized_vector(reference)
    _, cand, cand_norm = _normalized_vector(candidate)
    overlaps = tuple(a.conjugate() * b for a, b in zip(ref, cand))
    overlap = complex(fsum(v.real for v in overlaps), fsum(v.imag for v in overlaps))
    fidelity = min(1.0, max(0.0, abs(overlap) ** 2))
    return StatevectorComparison(
        fidelity=fidelity,
        global_phase_radians=atan2(overlap.imag, overlap.real) if abs(overlap) > 1e-15 else None,
        reference_norm=ref_norm, candidate_norm=cand_norm, dimension=len(ref),
    )
