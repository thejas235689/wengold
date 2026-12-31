"""Bounded, replayable trajectories for ideal projective circuit execution."""
from __future__ import annotations

from cmath import exp
from dataclasses import dataclass
from hashlib import sha256
import json
from math import cos, fsum, isfinite, pi, sin, sqrt
from random import Random
from types import MappingProxyType
from typing import Mapping

from quantum.core.circuit_ir import Circuit, NOISE_CHANNELS, Operation, validate_circuit
from quantum.service.debugger import QuantumDebugError

ENGINE = "WENGOLD ideal trajectory v1"
MAX_SEED = (1 << 31) - 1
MAX_SHOT = 1_000_000  # one-based; only the requested shot is executed
_MAX_QUBITS = 12
_MAX_CLBITS = 64
_MAX_OPERATIONS = 256
_MAX_STATE_ENTRIES = 180_000
_R = 1 / sqrt(2)
_FIXED = {
    "I": (1, 0, 0, 1), "H": (_R, _R, _R, -_R),
    "X": (0, 1, 1, 0), "Y": (0, -1j, 1j, 0), "Z": (1, 0, 0, -1),
    "S": (1, 0, 0, 1j), "SDG": (1, 0, 0, -1j),
    "T": (1, 0, 0, exp(1j * pi / 4)), "TDG": (1, 0, 0, exp(-1j * pi / 4)),
    "SX": ((1+1j)/2, (1-1j)/2, (1-1j)/2, (1+1j)/2),
}


@dataclass(frozen=True)
class Measurement:
    qubit: int
    classical_bit: int | None
    value: int
    probability: float  # conditional probability of the sampled value


@dataclass(frozen=True)
class ShotSnapshot:
    step: int
    operation_id: str | None
    gate: str
    statevector: tuple[tuple[float, float], ...]
    probabilities: Mapping[str, float]
    classical_bits: tuple[int, ...]  # c[0] first; display reverses it
    measurements: tuple[Measurement, ...] = ()
    execution_time_ms: float | None = None  # not measured by the reference engine

    @property
    def classical_display(self) -> str:
        return "".join(map(str, reversed(self.classical_bits)))


@dataclass(frozen=True)
class ShotTrajectory:
    circuit_id: str
    circuit_digest: str
    seed: int
    shot: int
    snapshots: tuple[ShotSnapshot, ...]
    backend: str = ENGINE

    @property
    def num_steps(self) -> int:
        return len(self.snapshots) - 1

    @property
    def replay_key(self) -> str:
        return f"{self.backend}:{self.circuit_digest}:{self.seed}:{self.shot}"

    def snapshot(self, step: int) -> ShotSnapshot:
        if not 0 <= step <= self.num_steps:
            raise IndexError(f"trajectory step {step} outside 0..{self.num_steps}")
        return self.snapshots[step]


def _single(state, qubit, matrix, controls=()):
    bit = 1 << qubit
    control_mask = sum(1 << q for q in controls)
    a, b, c, d = matrix
    for index in range(len(state)):
        if not index & bit and index & control_mask == control_mask:
            other = index | bit
            low, high = state[index], state[other]
            state[index], state[other] = a * low + b * high, c * low + d * high


def _swap(state, first, second, controls=(), *, imaginary=False):
    first_bit, second_bit = 1 << first, 1 << second
    mask = first_bit | second_bit
    control_mask = sum(1 << q for q in controls)
    phase = 1j if imaginary else 1
    for index in range(len(state)):
        if index & mask == first_bit and index & control_mask == control_mask:
            other = index ^ mask
            state[index], state[other] = phase * state[other], phase * state[index]


def _rotation(state, op, gate):
    angle = op.params[0] / 2
    c, s = cos(angle), sin(angle)
    if len(op.targets) == 1:
        matrix = {"RX": (c, -1j*s, -1j*s, c), "RY": (c, -s, s, c),
                  "RZ": (exp(-1j*angle), 0, 0, exp(1j*angle))}[gate]
        _single(state, op.targets[0], matrix)
        return
    mask = sum(1 << q for q in op.targets)
    original = tuple(state)
    for index, amplitude in enumerate(original):
        odd = (index & mask).bit_count() == 1
        if gate == "RZZ":
            transformed = -amplitude if odd else amplitude
        elif gate == "RYY":
            transformed = original[index ^ mask] * (1 if odd else -1)
        else:
            transformed = original[index ^ mask]
        state[index] = c * amplitude - 1j * s * transformed


def _apply_gate(state, op):
    gate = op.gate.upper()
    if gate in _FIXED:
        _single(state, op.targets[0], _FIXED[gate])
    elif gate in {"CNOT", "CX", "CCX", "TOFFOLI"}:
        _single(state, op.targets[0], _FIXED["X"], op.controls)
    elif gate == "CZ":
        _single(state, op.targets[1], _FIXED["Z"], (op.targets[0],))
    elif gate in {"SWAP", "CSWAP", "ISWAP"}:
        _swap(state, *op.targets, op.controls, imaginary=gate == "ISWAP")
    elif gate in {"RX", "RY", "RZ", "RXX", "RYY", "RZZ"}:
        _rotation(state, op, gate)
    elif gate != "BARRIER":
        raise QuantumDebugError(f"unsupported trajectory gate {gate} at {op.id!r}")


def _measure(state, qubit, rng):
    bit = 1 << qubit
    weights = [0.0, 0.0]
    for index, amplitude in enumerate(state):
        weights[int(bool(index & bit))] += abs(amplitude) ** 2
    total = fsum(weights)
    value = int(rng.random() < weights[1] / total)
    probability = weights[value] / total
    scale = 1 / sqrt(weights[value])
    for index, amplitude in enumerate(state):
        state[index] = amplitude * scale if bool(index & bit) == value else 0j
    return value, probability


def build_shot_trajectory(circuit: Circuit, *, seed: int = 7, shot: int = 1) -> ShotTrajectory:
    """Replay one deterministic shot, independent of the selected simulator.

    The RNG is shot-local, so replaying shot 700 does not simulate 699 preceding
    shots. Snapshot order is q[n-1]..q[0], with q0 the least-significant bit.
    """
    if type(seed) is not int or not 0 <= seed <= MAX_SEED:
        raise QuantumDebugError(f"trajectory seed must be in 0..{MAX_SEED}")
    if type(shot) is not int or not 1 <= shot <= MAX_SHOT:
        raise QuantumDebugError(f"shot must be in 1..{MAX_SHOT}")
    steps = len(circuit.operations)
    n = circuit.num_qubits
    if (n < 1 or n > _MAX_QUBITS or not 0 <= circuit.num_clbits <= _MAX_CLBITS
            or steps > _MAX_OPERATIONS or (steps + 1) << n > _MAX_STATE_ENTRIES):
        raise QuantumDebugError("shot trajectory exceeds the snapshot/work budget")
    validate_circuit(circuit)
    # Ignore non-semantic display metadata. The digest identifies exactly the
    # executable IR, including stable operation identifiers and ordering.
    records = []
    for op in circuit.operations:
        if op.gate.upper() in NOISE_CHANNELS:
            raise QuantumDebugError(f"{op.gate.upper()} at {op.id!r} is not supported by ideal replay")
        if op.gate.upper() == "DELAY":
            raise QuantumDebugError(f"DELAY at {op.id!r} has no ideal timing model")
        for parameter in op.params:
            try:
                finite = isfinite(parameter)
            except (TypeError, OverflowError):
                finite = False
            if not finite:
                raise QuantumDebugError(f"non-finite rotation at operation {op.id!r}")
        record = op.to_dict()
        record.pop("metadata")
        records.append(record)
    payload = [circuit.schema_version, circuit.circuit_id, n, circuit.num_clbits, records]
    fingerprint = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    rng = Random((seed << 32) | shot)
    bits = [0] * circuit.num_clbits
    state = [1 + 0j] + [0j] * ((1 << n) - 1)
    labels = tuple(format(i, f"0{n}b") for i in range(len(state)))

    def capture(step, op=None, measurements=()):
        return ShotSnapshot(
            step, op.id if op else None, op.gate.upper() if op else "INITIAL",
            tuple((a.real, a.imag) for a in state),
            MappingProxyType({k: abs(a) ** 2 for k, a in zip(labels, state) if a != 0}),
            tuple(bits), tuple(measurements),
        )

    snapshots = [capture(0)]
    for step, op in enumerate(circuit.operations, start=1):
        gate = op.gate.upper()
        events = []
        if gate == "MEASURE":
            for qubit, classical in zip(op.targets, op.classical_bits):
                value, probability = _measure(state, qubit, rng)
                bits[classical] = value
                events.append(Measurement(qubit, classical, value, probability))
        elif gate == "RESET":
            for qubit in op.targets:
                value, probability = _measure(state, qubit, rng)
                if value:
                    _single(state, qubit, _FIXED["X"])
                events.append(Measurement(qubit, None, value, probability))
        else:
            _apply_gate(state, op)
        snapshots.append(capture(step, op, events))
    return ShotTrajectory(circuit.circuit_id, fingerprint, seed, shot, tuple(snapshots))
