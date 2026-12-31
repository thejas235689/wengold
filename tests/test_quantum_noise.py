"""Independent analytic and provider controls for explicit noise operations."""
import math

import numpy as np
import pytest

from quantum.backends import create_backend
from quantum.backends.base import (BackendUnavailable, SimulationResult, encode_density_matrix,
                                   noise_channels)
from quantum.core.circuit_ir import (Circuit, CircuitValidationError, NOISE_CHANNELS, Operation,
                                     validate_circuit)
from quantum.core.openqasm3 import export_openqasm3
from quantum.service.debugger import QuantumDebugError, build_debug_trace
from quantum.service.trajectory import build_shot_trajectory
from quantum.verification.differential import compare_density_result, compare_measured_result


def backend(name):
    pytest.importorskip(name)
    if name == "qiskit":
        pytest.importorskip("qiskit_aer")
    engine = create_backend(name)
    assert engine.capabilities()["noise"] is True
    assert NOISE_CHANNELS <= set(engine.capabilities()["supported_gates"])
    return engine


@pytest.mark.parametrize("channel", sorted(NOISE_CHANNELS))
@pytest.mark.parametrize("p", [0, 0.3, 1])
@pytest.mark.parametrize("name", ["qiskit", "cirq"])
def test_actual_provider_noise_matches_independent_bloch_reference(name, channel, p):
    # Prepare q1 in a generic state with all three Bloch components nonzero,
    # q0=1 as a spectator to detect endianness or incorrect target selection.
    theta, phi = 0.87, 0.63
    x, y, z = math.sin(theta)*math.cos(phi), math.sin(theta)*math.sin(phi), math.cos(theta)
    if channel == "BIT_FLIP":
        y, z = (1-2*p)*y, (1-2*p)*z
    elif channel == "PHASE_FLIP":
        x, y = (1-2*p)*x, (1-2*p)*y
    elif channel == "DEPOLARIZING":
        x, y, z = (1-4*p/3)*x, (1-4*p/3)*y, (1-4*p/3)*z
    elif channel == "AMPLITUDE_DAMPING":
        x, y, z = math.sqrt(1-p)*x, math.sqrt(1-p)*y, (1-p)*z+p
    else:
        x, y = math.sqrt(1-p)*x, math.sqrt(1-p)*y
    expected = np.kron(np.array([[1+z, x-1j*y], [x+1j*y, 1-z]])/2, np.diag([0, 1]))
    circuit = Circuit("noise", 2, (
        Operation("spectator", "X", (0,)), Operation("ry", "RY", (1,), params=(theta,)),
        Operation("rz", "RZ", (1,), params=(phi,)), Operation("noise", channel, (1,), params=(p,)),
    ))
    result = backend(name).run(circuit, shots=77, seed=3)
    assert result.metadata["noise_channels"] == [channel]
    assert result.metadata["method"].endswith("noise_ensemble")
    assert compare_density_result(result, expected).matches
    assert result.shots is None and result.statevector is None and not result.counts
    assert Circuit.from_dict(circuit.to_dict()) == circuit


@pytest.mark.parametrize("name", ["qiskit", "cirq"])
def test_entangled_amplitude_damping_preserves_canonical_correlations(name):
    p = 0.36
    circuit = Circuit("bell-damp", 2, (Operation("h", "H", (0,)),
        Operation("cx", "CNOT", (1,), (0,)), Operation("damp", "AMPLITUDE_DAMPING", (0,), params=(p,))))
    # q0 decays |11> -> |10>, without changing q1.
    expected = np.diag([0.5, 0, p/2, (1-p)/2]).astype(complex)
    expected[0, 3] = expected[3, 0] = math.sqrt(1-p)/2
    for seed in (1, 2):
        result = backend(name).run(circuit, seed=seed)
        assert compare_density_result(result, expected).matches


@pytest.mark.parametrize("name", ["qiskit", "cirq"])
def test_sampled_noise_nonterminal_classical_mapping_and_statistics(name):
    engine = backend(name)
    circuit = Circuit("mid-noise", 2, (
        Operation("x", "X", (1,)),
        Operation("flip", "BIT_FLIP", (1,), params=(1,)),
        Operation("mid", "MEASURE", (1,), classical_bits=(2,)),
        Operation("x2", "X", (1,)),
        Operation("read", "MEASURE", (1,), classical_bits=(0,)),
        Operation("h", "H", (0,)), Operation("phase", "PHASE_FLIP", (0,), params=(1,)),
        Operation("h2", "H", (0,)), Operation("read0", "MEASURE", (0,), classical_bits=(1,)),
    ), num_clbits=3)
    result = engine.run(circuit, shots=64, seed=19)
    assert result.counts == {"011": 64}
    assert result.density_matrix is None and result.statevector is None
    assert result.metadata["method"].endswith("noise_sampling")

    random = Circuit("statistical", 2, (Operation("noise", "BIT_FLIP", (1,), params=(0.25,)),
        Operation("read", "MEASURE", (1,), classical_bits=(0,))), num_clbits=2)
    result = engine.run(random, shots=4096, seed=17)
    assert compare_measured_result(result, {"00": 0.75, "01": 0.25}).compatible


@pytest.mark.parametrize("p", [float("nan"), float("inf"), -0.01, 1.001, True, "0.2"])
def test_noise_parameters_fail_closed(p):
    with pytest.raises(CircuitValidationError):
        validate_circuit(Circuit("bad", 1, (Operation("n", "BIT_FLIP", (0,), params=(p,)),)))


@pytest.mark.parametrize("op", [
    Operation("n", "BIT_FLIP", (0, 1), params=(0.2,)),
    Operation("n", "PHASE_FLIP", (0,), (1,), params=(0.2,)),
    Operation("n", "DEPOLARIZING", (0,)),
    Operation("n", "PHASE_DAMPING", (0,), params=(0.2, 0.3)),
    Operation("n", "AMPLITUDE_DAMPING", (0,), params=(0.2,), classical_bits=(0,)),
])
def test_noise_arity_and_classical_operands_rejected(op):
    with pytest.raises(CircuitValidationError):
        validate_circuit(Circuit("bad", 2, (op,), num_clbits=1))


def test_noiseless_tools_and_qu_est_reject_without_silently_ignoring_channel(monkeypatch):
    circuit = Circuit("noise", 1, (Operation("noise", "BIT_FLIP", (0,), params=(0.2,)),))
    with pytest.raises(CircuitValidationError, match="does not support BIT_FLIP"):
        export_openqasm3(circuit)
    with pytest.raises(QuantumDebugError, match="not supported by ideal replay"):
        build_shot_trajectory(circuit)
    with pytest.raises(QuantumDebugError, match="not supported by the statevector debugger"):
        build_debug_trace(circuit, None)  # reject before invoking any backend
    from quantum.backends import quest_backend
    monkeypatch.setattr(quest_backend, "_quest_bridge", object())
    with pytest.raises(BackendUnavailable, match="does not support explicit noise"):
        quest_backend.QuESTBackend().run(circuit)


def test_noise_budget_rejects_oversized_before_simulator_call():
    n = Operation("noise", "BIT_FLIP", (0,), params=(0.2,))
    with pytest.raises(BackendUnavailable, match="10 qubits"):
        noise_channels(Circuit("wide", 11, (n,)), 1)
    measured = Circuit("large", 10, (n, Operation("m", "MEASURE", (0,), classical_bits=(0,))),
                       num_clbits=1)
    with pytest.raises(BackendUnavailable, match="density-work budget"):
        noise_channels(measured, 1024)


def test_density_verifier_detects_far_state_nonphysical_and_false_probabilities():
    ref = np.diag([0.7, 0.3])
    result = SimulationResult("id", "fake", "COMPLETED", probabilities={"0": 0.7, "1": 0.3},
                              density_matrix=encode_density_matrix(ref))
    assert compare_density_result(result, ref).matches
    assert not compare_density_result(result, np.diag([0.3, 0.7])).matches
    result.probabilities = {"0": 1, "1": 0}
    assert not compare_density_result(result, ref).matches
    result.density_matrix = encode_density_matrix(np.array([[0.5, 1], [1, 0.5]]))
    with pytest.raises(ValueError, match="positive semidefinite"):
        compare_density_result(result, ref)


def test_editor_noise_controls_persist_independent_probability(tmp_path):
    pytest.importorskip("PyQt6")
    from PyQt6 import QtWidgets
    from quantum.ui.circuit_editor import build_editor

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    widget = build_editor(QtWidgets)
    try:
        widget.noise_combo.setCurrentIndex(widget.noise_combo.findData("PHASE_DAMPING"))
        widget.noise_input.setValue(0.25)
        assert widget.noise_button.gate == "PHASE_DAMPING"
        assert widget.canvas.place_gate(widget.noise_button.gate, 1, 1)
        widget.noise_input.setValue(0.5)
        assert widget.canvas.place_gate("BIT_FLIP", 0, 2)
        before = widget.to_circuit()
        assert [op.params for op in before.operations] == [(0.25,), (0.5,)]
        path = tmp_path / "noisy.json"
        widget.save_circuit(path)
        widget.undo_button.click()
        widget.open_circuit(path)
        assert widget.to_circuit() == before
        with pytest.raises(CircuitValidationError):
            widget.save_circuit(tmp_path / "unsupported.qasm", qasm=True)
        assert not (tmp_path / "unsupported.qasm").exists()
    finally:
        widget.close()
        app.processEvents()


@pytest.mark.parametrize("name", ["qiskit", "cirq"])
def test_large_exact_ensemble_does_not_export_unbounded_density(name):
    engine = backend(name)
    circuit = Circuit("probabilities-only", 9, (
        Operation("noise", "BIT_FLIP", (8,), params=(0.4,)),
    ))
    result = engine.run(circuit, seed=3)
    assert result.density_matrix is None and result.shots is None and result.statevector is None
    assert result.probabilities["000000000"] == pytest.approx(0.6)
    assert result.probabilities["100000000"] == pytest.approx(0.4)
    assert sum(result.probabilities.values()) == pytest.approx(1.0)


def test_actual_editor_worker_displays_noisy_density_not_stale_statevector():
    pytest.importorskip("PyQt6")
    pytest.importorskip("matplotlib")
    backend("qiskit")
    from PyQt6 import QtWidgets
    from quantum.ui.circuit_editor import build_editor
    import time

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    widget = build_editor(QtWidgets)
    try:
        widget.canvas.set_circuit(Circuit("worker", 1, (
            Operation("x", "X", (0,)),
            Operation("damp", "AMPLITUDE_DAMPING", (0,), params=(0.25,)),
        )))
        widget.state_visualizer.set_statevector([[1, 0], [0, 0]])
        widget.run_simulation()
        deadline = time.monotonic() + 20
        while widget.has_running_jobs() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        app.processEvents()
        assert not widget.has_running_jobs()
        assert "COMPLETED" in widget.status_label.text()
        assert "density matrix + probabilities" in widget.status_label.text()
        visualizer = widget.state_visualizer
        assert visualizer._amplitudes.rowCount() == 0
        assert visualizer.tabs.currentWidget() is visualizer._density_canvas
        assert np.asarray(visualizer._density.axes[0].images[0].get_array()) == pytest.approx(
            np.diag([0.25, 0.75]))
    finally:
        # Never destroy a live Qt worker if an assertion above fails.
        for worker in widget._workers[:]:
            worker.wait()
        app.processEvents()
        widget.close()
        app.processEvents()
