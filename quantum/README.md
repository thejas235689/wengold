# WENGOLD Quantum Design Studio

This package is an additive quantum-circuit workspace for WENGOLD. It establishes a typed, backend-neutral circuit IR, lazy backend discovery, validation, a PyQt6 circuit editor, and a standalone launcher. Optional simulator dependencies are only reported available when installed and, for QuEST, when the native extension is compiled.

## Development install

```sh
python3.11 -m venv .venv-quantum
. .venv-quantum/bin/activate
python -m pip install -e '.[quantum]'
python -m pip install -e '.[native]'
python -m quantum_app
```

### Optional engines and Linux installation

The Linux launcher does not automatically install optional simulator packages.
For an isolated installation from a complete checkout:

```sh
python3.11 -m venv .venv-quantum
. .venv-quantum/bin/activate
python -m pip install '.[native,quantum]'
wengold-quantum --check-backends --require-backend qiskit --require-backend cirq
wengold-quantum
wengold desktop --native /path/to/project
```

Use the same interpreter for installing and running dependencies. The headless
check performs a tiny ideal Bell-state simulation for each discovered local
engine. JSON reports missing dependencies, execution failures, or a passed smoke
with fidelity. Missing optional engines do not fail the command unless explicitly
required; an installed engine that fails the smoke always causes exit 1.
A pass is not full backend certification, noise validation, or hardware testing.
The ideal shot replay has no optional simulator dependency.

QuEST is a native C/C++ dependency and is built separately; see [quantum/native/README.md](native/README.md) for the pinned v4.2.0 bridge build and [docs/quantum/architecture.md](../docs/quantum/architecture.md) for the backend contract. Qiskit and Cirq are optional runtime dependencies.

## Current capabilities

- Backend-neutral JSON circuit IR with operation IDs, qubit operands, parameters, classical operands and schema version.
- Atomic `.wqproj` save/load with format-version validation.
- Validation for qubit bounds, duplicate IDs, gate arity and parameter shape.
- Qiskit and Cirq adapters, plus an optional QuEST v4.2.0 pybind11 CPU bridge (20-qubit desktop safety cap).
- PyQt6 drag-and-drop editor with backend selector, shot control and isolated cancellable local simulation processes.
- Explicit single-qubit noise channels in Qiskit Aer and Cirq with bounded exact density ensembles and sampled counts; see [channel definitions and limits](../docs/QUANTUM_DESIGN_STUDIO.md#explicit-local-noise-channels).
- Bloch-sphere reduced-state vectors, Q-sphere probability/relative-phase points and measurement histograms.
- Strict OpenQASM 3 supported-subset import/export; unsupported syntax raises a validation error instead of being silently dropped.
- Gate-by-gate debugger: actual incremental Aer boundaries or exact prefix replay, bounded developer checkpoint cache, amplitude/norm comparison, and separate ideal and provider-shot workflows.

## Project persistence and OpenQASM 3

Use `quantum.core.project.save_project(path, circuit, metadata=...)` and `load_project(path)` for atomic `.wqproj` persistence.

Use `import_openqasm3(source)` and `export_openqasm3(circuit)` from `quantum.core.openqasm3`. The supported subset includes indexed single-qubit gates, RX/RY/RZ numeric expressions using `pi`, CX/CNOT, CZ, SWAP, CCX, CSWAP, measurement, reset and barriers. Custom gate declarations, control flow, whole-register broadcast, timing and opaque pragmas are not supported.

## Running and inspecting a circuit

Launch with `python -m quantum_app`. Drag gates onto the circuit wires, choose Qiskit, Cirq or QuEST, set the shot count, and select **Run simulation**. Runs execute in a dedicated local process controlled by Qt. Cancel an active job with **Cancel quantum job**; the workspace remains busy until the worker exits. A statevector result updates the reduced-state Bloch spheres and Q-sphere; a sampled result updates the measurement histogram. The Q-sphere limits rendering to the 2,048 highest-probability populated basis states.

## Gate-by-gate debug trace (GUI and developer API)

```python
from quantum.backends import create_backend
from quantum.service.debugger import build_debug_trace

trace = build_debug_trace(circuit, create_backend("qiskit"))
for snapshot in trace.snapshots:
    print(snapshot.step, snapshot.operation_id, snapshot.gate)
    print(snapshot.statevector, snapshot.probabilities)
```

In the editor, select **Build debug trace** to compute snapshots in an isolated cancellable local process. Use **Previous**, **Next** or the step slider to navigate; the active gate is outlined on the circuit and its snapshot is loaded into the State Visualizer. The panel reports operation ID, backend, execution time and probability L1 change from the prior step. Starting a new normal simulation clears the previous debug trace.\n\nThe pure-state debug trace remains **unitary-only**. Qiskit Aer now captures the boundaries in one actual SDK execution; Cirq and QuEST use prefix replay. Exact developer API checkpoints use a bounded process-local LRU (not persisted between desktop jobs). For circuits with measurement/reset, **Capture Aer shot** performs a separate seeded provider shot with collapsed quantum snapshots and final classical bits only. **Replay shot** remains the independent ideal reference model. See [the full editor and cache limits](../docs/QUANTUM_DESIGN_STUDIO.md#verified-incremental-and-actual-provider-shot-traces). These are simulator diagnostics, not formal equivalence or hardware validation.

## Verification boundary

A successful simulation is not proof of circuit equivalence. Cross-backend comparisons must account for global phase, endianness, supported gate sets, floating-point tolerances and sampling uncertainty. No backend is labelled verified unless actual tests execute in CI.
