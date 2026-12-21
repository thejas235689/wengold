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
are exported for these circuits up to 8 qubits. The gate debugger
currently traces unitary-only circuits, and refuses oversized replay workloads
before running. Simulator results use basis order `q[n-1] ... q[0]`.

The quantum CI runs reference and cross-provider checks for Bell/GHZ, relative
phase, asymmetric basis permutations, coherent teleportation, QFT, and Grover. It checks both the source desktop
and launchers installed outside the checkout.

```sh
wengold-quantum example.qasm
QT_QPA_PLATFORM=offscreen wengold-quantum example.qasm --screenshot studio.png
```

Current limits: QuEST is CPU-only, lacks reset and nonterminal measurements,
and does not expose a density-matrix result. This editor does not yet provide
general noise channels, GPU/MPI or hardware provider execution, or a
measurement-trajectory debugger. The OpenQASM interface is deliberately a
subset, not a full OpenQASM compiler.
