# Quantum Design Studio

Open the **Quantum Studio** tab in the WENGOLD desktop, or start the standalone
editor with `wengold-quantum`. Install the `native,quantum` extras to enable Qt,
plots and the Qiskit Aer and Cirq providers. The Linux user and Debian
installers include the standalone launcher; simulator dependencies remain
optional. The QuEST CPU bridge is built separately.

Open or save a WENGOLD circuit JSON project, or import/export the supported
OpenQASM 3 subset. Unsupported QASM reports an error without replacing the
existing circuit. Circuits execute left-to-right; gates sharing a column retain
their insertion order. The angle control applies to new rotation gates. Undo
and redo apply to edits or replacements in the current editor.

The visualizer separates statevector amplitudes, reduced-state Bloch vectors,
Q-sphere, measured counts, exact ensemble probabilities, and density magnitudes and phases. A mixed state is
not presented as a pure statevector. Qiskit and Cirq use exact ensemble
probabilities for unmeasured RESET on up to 10 qubits. Density matrix results
are exported for these circuits up to 8 qubits. The provider-based **Build debug trace** command traces unitary-only circuits
and refuses oversized replay workloads before running. Simulator results use
basis order `q[n-1] ... q[0]`.

The quantum CI runs reference and cross-provider checks for Bell/GHZ, relative
phase, asymmetric basis permutations, coherent teleportation, QFT, and Grover. It checks both the source desktop
and launchers installed outside the checkout.

```sh
wengold-quantum example.qasm
QT_QPA_PLATFORM=offscreen wengold-quantum example.qasm --screenshot studio.png
```

Current limits: QuEST is CPU-only, lacks reset and nonterminal measurements,
and does not expose a density-matrix result or explicit noise channels. GPU/MPI,
hardware providers and calibrated device-wide noise are not implemented. The OpenQASM interface is deliberately a
subset, not a full OpenQASM compiler.

## Replay a measured shot

Set **Ideal replay seed** and a one-based **Shot #**, then click **Replay shot**.
Step through snapshots with the debugger slider or **Previous** and **Next**.
The gate's stable IR operation ID appears in the evidence. **Show highlighted
gate** cross-probes that operation on the circuit canvas. Each measurement
shows its qubit, classical destination, sampled value, and the conditional
probability of that value. The classical register reads c[n-1] through c[0].
RESET records its sampled branch but does not write to the classical register.

Replay uses WENGOLD's independent ideal, noiseless statevector model. It is
not a replay of actual Qiskit, Cirq, QuEST, or hardware shot records. A shot
starts in |0…0⟩, retains measurement collapse, and applies the next operation
to the collapsed state. Reusing the same circuit, seed, and shot with the same
replay engine reproduces that trajectory; it does not run preceding shots.
The projective model does not model delays, noise, classical branching, or
backend randomness. Replay is bounded to 12 qubits, 64 classical bits,
256 operations, and 180,000 aggregate snapshot amplitudes, whichever limit
is reached first. Larger requests fail before simulation.

Python example:

```python
from quantum.core.circuit_ir import Circuit, Operation
from quantum.service.trajectory import build_shot_trajectory

circuit = Circuit("bell", 2, (
    Operation("h0", "H", (0,)),
    Operation("cx01", "CNOT", (1,), (0,)),
    Operation("readout", "MEASURE", (0, 1), classical_bits=(0, 1)),
), num_clbits=2)
trace = build_shot_trajectory(circuit, seed=19, shot=5)
print(trace.replay_key, trace.snapshot(trace.num_steps).classical_display)
```


## Explicit local noise channels

Select a channel, set **Probability p** in [0, 1], and drag **Drag noise onto
wire** to insert the operation at a specific circuit position. These are
single-qubit channels, not gate-error rates automatically applied to every gate.

| Operation | Semantics |
|---|---|
| BIT_FLIP | Apply X with probability p, otherwise identity |
| PHASE_FLIP | Apply Z with probability p, otherwise identity |
| DEPOLARIZING | Apply X, Y or Z with probability p/3 each, identity with 1-p (p=3/4 is fully depolarizing) |
| AMPLITUDE_DAMPING | Apply energy relaxation, excited-state population decays by fraction p, coherence scales by sqrt(1-p) |
| PHASE_DAMPING | Preserve populations while coherence scales by sqrt(1-p) |

Qiskit Aer and Cirq execute explicit noise with their density-matrix
simulators. Unmeasured results report exact ensemble probabilities (not a
one-shot statevector) and export density-matrix complex pairs through 8
qubits; density computation is limited to 10 qubits. Measured circuits
return sampled classical counts in the canonical classical order; no final
density/statevector is implied. Both support nonterminal measurements around
noise operations. To bound desktop work, explicit-noise cases also reject a
conservative estimate above 100,000,000 density entries × operations ×
repetitions (shots for measured circuits, one for exact ensembles).
JSON persistence retains channel identity and parameter. OpenQASM export,
QuEST CPU, pure-state debug tracing and ideal replay reject these operations
rather than omitting noise. These are explicit idealized channels, not
device calibration, correlated/crosstalk noise or noisy-shot trajectory replay.

```python
from quantum.core.circuit_ir import Circuit, Operation
from quantum.service.simulation import run_circuit
from quantum.verification.differential import compare_density_result
circuit = Circuit("relax", 1, (
    Operation("prepare", "X", (0,)),
    Operation("relax", "AMPLITUDE_DAMPING", (0,), params=(0.3,)),
))
result = run_circuit(circuit, "qiskit")
comparison = compare_density_result(result, [[0.3, 0], [0, 0.7]])
assert comparison.matches
```

The differential verifier checks physicality, canonical probabilities,
matrix elements, and trace distance against an independent expected density.
Provider tests use analytic Bloch-vector transformations, asymmetric
spectator qubits, entangled relaxation, and independent sampled-distribution
checks.


## Cancel a local simulator or replay job

Click **Cancel quantum job** while a simulation, provider debug trace, or
ideal shot replay is active. Quantum Studio executes these jobs in a dedicated
local Python process, not an interruptible Python/Qt thread. Cancelling
terminates that process (including its native in-process simulation threads);
the workspace remains locked until the process has actually exited. The
cancelled result is discarded even if the child already wrote a response but
the UI has not yet accepted it. No partial trace is published and no new
simulation result replaces the previous visualization on cancellation. The
status explicitly reports cancellation; a new job can then be started.

The close and project-switch guards remain active during process shutdown.
The process exchanges bounded, versioned JSON in a private temporary
directory (2 MiB request, 128 MiB response); response files are atomically
published and cleaned when the child is reaped. Crash, malformed/oversized
response, failed launch and backend errors are failures, never success or
cancellation. Rendering or decoding an already accepted result is not a
cancellable job. This feature applies only to the local Qiskit Aer, Cirq and
QuEST CPU adapters and ideal replay; it is not a remote provider/hardware
cancellation protocol and does not promise termination of future independently
spawned backend processes.

## Inspect and compare pure-state snapshots

**Inspect amplitudes** opens the selected debug/replay snapshot's basis
amplitude table. It displays up to 64 largest nonzero components (canonical
q[n-1]…q[0] labels), real and imaginary parts, raw magnitude, phase in radians
and normalized probability, with the input norm. Zero-amplitude phase is
undefined. The bounded table is also available without Matplotlib.

Choose a **Reference step**, move the debugger's current step and click
**Compare reference vs current**. The comparison reports squared normalized
overlap (fidelity), reference/current norms and the phase of that overlap.
This phase represents a relative global phase only for phase-equivalent
states; it is undefined for orthogonal states. Changing either step clears the
old comparison. Editing the circuit invalidates the trace/comparison; sampled
counts or exact mixed-state density results never acquire a pure-state
amplitude table.

Developer APIs: `quantum.service.debugger.amplitude_rows(vector, threshold=0,
limit=None)`, `inspect_amplitudes` (returns rows and input norm), and
`compare_statevectors(reference, candidate)`. The latter is a pure-state
diagnostic, not circuit-equivalence proof or cross-hardware/noise validation.

## Verified incremental and actual provider shot traces

The Qiskit Aer unitary debugger now captures labelled statevectors after every
gate (and the initial boundary) in **one real simulator execution**, using
canonical wire order and no layout optimization. Cirq and QuEST retain exact
prefix replay. The debugger validates dimensions, norm and the corresponding
basis probabilities at each boundary. It refuses nonunitary circuits for this
pure-state trace. The trace panel reports its execution mode and the number of
reused cached boundaries.

Developer APIs support a thread-safe, 512-entry checkpoint LRU, additionally
limited to 64 MiB estimated numerical payload. The key covers adapter semantic
and package/build identity, seed, circuit dimensions/id/metadata and ordered
operation IDs/parameters. Unknown adapter identity, opaque metadata or an
unspecified seed bypass cache. `build_debug_trace(..., use_cache=False)` also
bypasses cache. `debug_checkpoint_cache_info()` and
`clear_debug_checkpoint_cache()` expose/reset counters. Fully cached
incremental traces use zero simulator executions; a partial incremental cache
miss runs one complete incremental circuit (not arbitrary SDK state restart).
The desktop's isolated cancellable processes keep **process-local** caches;
they do not reuse checkpoints between separate GUI jobs.

For uncalibrated measured circuits, choose Qiskit and click **Capture Aer shot**
to execute a separate actual seeded simulator shot with collapsed quantum
snapshots. The selected one-based shot uses effective seed `seed + shot - 1`
and does not execute earlier shots. Quantum snapshots cross-probe operation IDs;
only the **final classical register** is shown, not guessed per-step history.
This is distinct from **Replay shot**, WENGOLD's independent ideal reference
model. Both run through the same cancellable local job protocol. Qiskit supports
unitary gates, measurement, reset and barrier in provider-shot traces; noise
channels and DELAY are rejected. Cirq and QuEST provider-shot tracing are not
implemented. `build_measurement_trajectories` provides bounded batches of at
most 128 independently seeded shots with an aggregate snapshot/work budget.
No hardware or noisy trajectory claims.

### Bounded verified optimization assistant (developer API)

```python
from quantum.backends import create_backend
from quantum.service.optimization import optimize_unitary
from quantum.core.circuit_ir import Circuit, Operation

circuit = Circuit("example", 2, (
    Operation("h1", "H", (0,)),
    Operation("h2", "H", (0,)),
    Operation("cx", "CX", (1,), (0,)),
))
result = optimize_unitary(circuit, create_backend("qiskit"))
print(result.removed_operation_ids)
print(result.evidence)
print(result.before, result.after)
```

The deterministic assistant proposes removing unannotated identities and
adjacent inverse pairs (including self-inverse gates and S/SDG, T/TDG).
It preserves barriers, annotated gates and retained operation IDs. The
returned candidate includes numerical full-unitary comparison evidence
over **all** computational basis inputs (up to 4 qubits and 128 original
gates). Both matrices must be unitary and agree up to one common global
phase; permitting independent phases per basis output would miss a
relative-phase bug. An unavailable backend, unsupported gate, incompatible
candidate or nonunitary/timing operation raises instead of returning an
unverified candidate. The original circuit is unchanged.
`compare_circuit_unitaries` can also check a separately proposed candidate.

Resource estimates report IR operation count, unitary gate count, multi-qubit
gate count, logical layers respecting operand dependencies (barriers count as
layers), and raw complex128 statevector/matrix payload bytes. These are
algorithmic estimates, **not** peak provider memory, routing, physical timing,
hardware cost or calibrated device performance. The actual provider dependency
discovery status is explicitly unverified until the backend smoke runs.
QuEST GPU/MPI and hardware execution remain unsupported.

This is a bounded developer API, not an LLM agent, an interactive desktop
optimization button, symbolic formal proof, noisy circuit optimizer or
hardware validation. Regression includes actual Qiskit, Cirq and QuEST CPU
full-matrix positives, relative-phase and deliberately invalid optimization
negatives, independent analytic inverse phase gates (SDG/TDG), explicit
resource calculations and unsupported/malformed-result refusal.
