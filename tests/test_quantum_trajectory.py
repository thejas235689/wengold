import math
import time

import pytest

from quantum.core.circuit_ir import Circuit, Operation
from quantum.service.debugger import QuantumDebugError
from quantum.service.trajectory import ENGINE, build_shot_trajectory


def bell():
    return Circuit("bell-shot", 2, (
        Operation("h0", "H", (0,)),
        Operation("cx", "CNOT", (1,), (0,)),
        Operation("measure", "MEASURE", (0, 1), classical_bits=(1, 0)),
    ), num_clbits=2)


def test_bell_shots_correlate_and_are_random_access_replayable():
    observed = set()
    for shot in range(1, 25):
        trace = build_shot_trajectory(bell(), seed=19, shot=shot)
        assert trace == build_shot_trajectory(bell(), seed=19, shot=shot)
        assert trace.backend == ENGINE
        assert [step.operation_id for step in trace.snapshots] == [None, "h0", "cx", "measure"]
        final = trace.snapshot(3)
        first, second = final.measurements
        assert (first.qubit, first.classical_bit) == (0, 1)
        assert (second.qubit, second.classical_bit) == (1, 0)
        assert first.value == second.value
        assert first.probability == pytest.approx(0.5)
        assert second.probability == pytest.approx(1)
        assert final.probabilities == pytest.approx({final.classical_display: 1.0})
        observed.add(final.classical_display)
    assert observed == {"00", "11"}
    later = build_shot_trajectory(bell(), seed=19, shot=1_000_000)
    assert later == build_shot_trajectory(bell(), seed=19, shot=1_000_000)
    assert later.replay_key != build_shot_trajectory(bell(), seed=19).replay_key
    with pytest.raises(IndexError):
        later.snapshot(4)
    with pytest.raises(TypeError):
        later.snapshot(0).probabilities["00"] = 0.5


def test_mid_circuit_measurement_collapse_changes_following_gate():
    circuit = Circuit("collapse", 1, (
        Operation("h", "H", (0,)),
        Operation("first", "MEASURE", (0,), classical_bits=(0,)),
        Operation("invert", "X", (0,)),
        Operation("second", "MEASURE", (0,), classical_bits=(1,)),
    ), num_clbits=2)
    trace = build_shot_trajectory(circuit, seed=122, shot=45)
    first, invert, second = trace.snapshots[2:]
    before = first.measurements[0].value
    after = second.measurements[0].value
    assert before + after == 1
    assert first.probabilities == pytest.approx({str(before): 1})
    assert invert.probabilities == pytest.approx({str(after): 1})
    assert second.measurements[0].probability == pytest.approx(1)
    assert second.classical_display == f"{after}{before}"


def test_canonical_qubit_and_classical_order_are_independent():
    circuit = Circuit("ordering", 3, (
        Operation("x0", "X", (0,)),
        Operation("capture", "MEASURE", (0, 2), classical_bits=(2, 0)),
    ), num_clbits=3)
    trace = build_shot_trajectory(circuit)
    assert trace.snapshot(1).statevector[1] == (1.0, 0.0)
    assert trace.snapshot(2).probabilities == {"001": 1.0}
    assert trace.snapshot(2).classical_display == "100"


def test_reset_samples_and_returns_to_zero_without_writing_classical_bits():
    circuit = Circuit("reset-shot", 1, (
        Operation("x", "X", (0,)),
        Operation("reset", "RESET", (0,)),
        Operation("observe", "MEASURE", (0,), classical_bits=(0,)),
    ), num_clbits=1)
    trace = build_shot_trajectory(circuit)
    reset = trace.snapshot(2)
    assert reset.measurements[0].classical_bit is None
    assert reset.measurements[0].value == 1
    assert reset.probabilities == {"0": 1.0}
    assert trace.snapshot(3).classical_display == "0"


@pytest.mark.parametrize("gate, expected", [("RXX", -1j), ("RYY", 1j)])
def test_pauli_product_rotation_carries_relative_phase(gate, expected):
    circuit = Circuit(gate, 2, (Operation("r", gate, (0, 1), params=(math.pi,)),))
    result = build_shot_trajectory(circuit).snapshot(1)
    assert complex(*result.statevector[3]) == pytest.approx(expected)
    assert result.probabilities["11"] == pytest.approx(1)


@pytest.mark.parametrize("kwargs", [{"seed": -1}, {"seed": True}, {"shot": 0}, {"shot": 1_000_001}])
def test_invalid_replay_inputs_refused(kwargs):
    with pytest.raises(QuantumDebugError):
        build_shot_trajectory(bell(), **kwargs)


@pytest.mark.parametrize("circuit, reason", [
    (Circuit("wide", 13), "budget"),
    (Circuit("deep", 1, tuple(Operation(str(i), "H", (0,)) for i in range(257))), "budget"),
    (Circuit("wide-and-long", 12, tuple(Operation(str(i), "H", (0,)) for i in range(50))), "budget"),
    (Circuit("delay", 1, (Operation("d", "DELAY", (0,)),)), "timing model"),
    (Circuit("nan", 1, (Operation("nan", "RX", (0,), params=(math.nan,)),)), "non-finite"),
])
def test_unsupported_trajectory_rejected_before_execution(circuit, reason):
    with pytest.raises(QuantumDebugError, match=reason):
        build_shot_trajectory(circuit)


def test_quantum_editor_replays_a_shot_and_cross_probes_operation(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PyQt6")
    from PyQt6 import QtWidgets
    from quantum.ui.circuit_editor import build_editor
    from quantum.backends import registry

    def reject_provider(_name):
        pytest.fail("ideal replay must not use the selected provider")

    monkeypatch.setattr(registry, "create_backend", reject_provider)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    widget = build_editor(QtWidgets)
    widget.canvas.set_circuit(bell())
    widget.replay_seed_input.setValue(24)
    widget.replay_shot_input.setValue(5)

    def replay():
        widget.replay_button.click()
        deadline = time.monotonic() + 15
        while widget.has_running_jobs() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert not widget.has_running_jobs()
        assert widget.debug_trace is not None, widget.status_label.text()
        return widget.debug_trace

    try:
        trace = replay()
        assert "Ideal shot replay ready" in widget.status_label.text()
        assert (trace.seed, trace.shot) == (24, 5)
        widget.debug_slider.setValue(3)
        assert widget.canvas.debug_operation_id == "measure"
        assert widget.show_replay_gate_button.isEnabled()
        tabs = next(child for child in widget.findChildren(QtWidgets.QTabWidget)
                    if child.indexOf(widget.canvas) >= 0)
        assert tabs.currentWidget() is not widget.canvas
        widget.show_replay_gate_button.click()
        assert tabs.currentWidget() is widget.canvas
        evidence = widget.debug_summary.text()
        assert "q[0] → c[1]" in evidence
        assert "conditional p=0.5" in evidence
        assert "c[n-1:0]" in evidence
        assert replay().replay_key == trace.replay_key
        widget.undo_button.click()
        assert widget.debug_trace is None and not widget.debug_slider.isEnabled()
    finally:
        if not widget.has_running_jobs():
            widget.close()
        app.processEvents()
