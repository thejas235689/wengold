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
and does not expose a density-matrix result. This editor does not yet provide
general noise channels, GPU/MPI or hardware provider execution. The OpenQASM interface is deliberately a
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
