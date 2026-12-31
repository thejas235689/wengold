"""Modern amplitude inspector and phase-equivalent snapshot comparison."""
import cmath
import math
import time

import pytest

from quantum.core.circuit_ir import Circuit, Operation
from quantum.service.debugger import (
    QuantumDebugError, amplitude_rows, compare_statevectors, inspect_amplitudes,
)


def test_amplitude_rows_keep_raw_magnitude_and_normalized_probability():
    rows, norm = inspect_amplitudes(((1.0, 0.0), (0.0, 1.0)))
    assert norm == pytest.approx(math.sqrt(2))
    assert [row.basis_state for row in rows] == ["0", "1"]
    assert [row.magnitude for row in rows] == pytest.approx([1, 1])
    assert [row.probability for row in rows] == pytest.approx([0.5, 0.5])
    assert rows[1].phase_radians == pytest.approx(math.pi/2)
    zero = amplitude_rows(((1, 0), (0, 0)))
    assert zero[1].phase_radians is None
    assert len(amplitude_rows(((0.99, 0.0), (0.1, 0.0)), threshold=0.02)) == 1


@pytest.mark.parametrize("value", [[], [1], [1, 0, 0], [0, 0],
                                     [float("nan"), 0], [1, float("inf")], [[1], [0, 0]]])
def test_amplitude_vectors_reject_invalid_dimension_norm_or_values(value):
    with pytest.raises(QuantumDebugError):
        amplitude_rows(value)


def test_amplitude_invalid_filters_and_large_table_limit():
    for threshold in (-1, 1.01, float("inf")):
        with pytest.raises(ValueError, match="threshold"):
            amplitude_rows([1, 0], threshold=threshold)
    with pytest.raises(ValueError, match="limit"):
        amplitude_rows([1, 0], limit=0)
    rows = amplitude_rows([1] * 128, limit=64)
    assert len(rows) == 64
    assert rows[0].basis_state == "0000000" and rows[-1].basis_state == "0111111"
    assert sum(row.probability for row in rows) == pytest.approx(0.5)


def test_global_phase_invariant_fidelity_and_norm_extremes():
    reference = (1 / 2**0.5, 1j / 2**0.5)
    phase = cmath.exp(0.73j)
    result = compare_statevectors(reference, tuple(phase * value for value in reference))
    assert result.fidelity == pytest.approx(1.0)
    assert result.global_phase_radians == pytest.approx(0.73)
    assert result.dimension == 2
    assert result.reference_norm == pytest.approx(1)
    assert result.candidate_norm == pytest.approx(1)
    assert compare_statevectors([1e-300, 0], [1e300, 0]).fidelity == pytest.approx(1)
    orthogonal = compare_statevectors([1, 0], [0, 1])
    assert orthogonal.fidelity == 0 and orthogonal.global_phase_radians is None
    with pytest.raises(QuantumDebugError, match="dimensions differ"):
        compare_statevectors([1, 0], [1])
    with pytest.raises(QuantumDebugError, match="zero or invalid norm"):
        compare_statevectors([0, 0], [1, 0])


def test_current_qt_replay_comparison_amplitudes_clear_when_stale(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PyQt6")
    from PyQt6 import QtWidgets
    from quantum.ui.circuit_editor import build_editor

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    widget = build_editor(QtWidgets)
    try:
        widget.canvas.set_circuit(Circuit("compare", 1, (
            Operation("h", "H", (0,)), Operation("s", "S", (0,)),
        )))
        assert not widget.compare_button.isEnabled()
        widget.replay_button.click()
        deadline = time.monotonic() + 15
        while widget.has_running_jobs() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert not widget.has_running_jobs() and widget.debug_trace is not None
        assert widget.compare_button.isEnabled()
        widget.debug_slider.setValue(2)
        widget.inspect_amplitudes_button.click()
        assert widget.amplitude_table.columnCount() == 6
        assert widget.amplitude_table.rowCount() == 2
        assert float(widget.amplitude_table.item(1, 4).text()) == pytest.approx(math.pi/2, rel=1e-6)
        widget.comparison_baseline.setValue(1)
        widget.compare_button.click()
        text = widget.comparison_result.text()
        assert "Fidelity 0.5000000000" in text and "Overlap phase" in text
        assert "Reference norm" in text and "Current norm" in text
        widget.debug_slider.setValue(1)
        assert "Fidelity" not in widget.comparison_result.text()
        widget.compare_button.click()
        assert "Fidelity 1.0000000000" in widget.comparison_result.text()
        widget.undo_button.click()
        assert not widget.compare_button.isEnabled() and widget.debug_trace is None
        assert "Fidelity" not in widget.comparison_result.text()
    finally:
        for worker in widget._workers[:]:
            worker.cancel()
            worker.wait()
        app.processEvents()
        widget.close()
        app.processEvents()


def test_density_or_counts_cannot_retain_pure_amplitudes(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PyQt6")
    pytest.importorskip("matplotlib")
    from PyQt6 import QtWidgets
    from quantum.ui.state_visualizer import build_state_visualizer
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    widget = build_state_visualizer(QtWidgets)
    try:
        widget.set_statevector([[1, 0], [0, 0]])
        assert "||ψ|| = 1" in widget._summary.text()
        assert widget._amplitudes.rowCount() == 1
        widget.set_probabilities({"0": 0.5, "1": 0.5})
        widget.set_density_matrix([[[0.5, 0], [0, 0]], [[0, 0], [0.5, 0]]])
        assert widget._amplitudes.rowCount() == 0
        widget.set_measurements({"1": 5})
        assert widget._amplitudes.rowCount() == 0
    finally:
        widget.close()
        app.processEvents()
