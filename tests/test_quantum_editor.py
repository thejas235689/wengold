import pytest


def test_quantum_editor_builds_offscreen():
    pytest.importorskip("PyQt6")
    from PyQt6 import QtWidgets
    from quantum.ui.circuit_editor import build_editor

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    widget = build_editor(QtWidgets)
    assert widget.isWidgetType()
    assert widget.findChild(QtWidgets.QGraphicsView) is not None
    assert widget.to_circuit().num_qubits == 3
    assert widget.run_button.text() == "Run simulation"
    assert widget.debug_button.text() == "Build debug trace"
    assert widget.backend_combo.count() == 3
    assert callable(widget.run_simulation)
    assert callable(widget.run_debug_trace)
    assert widget.debug_slider.minimum() == 0
    assert widget.debug_slider.maximum() == 0
    assert not widget.debug_slider.isEnabled()
    assert not widget.debug_previous_button.isEnabled()
    assert not widget.debug_next_button.isEnabled()

    widget.canvas.operations.extend([
        {"id": "h0", "gate": "H", "qubits": [0], "column": 0},
        {"id": "cx01", "gate": "CNOT", "qubits": [0, 1], "column": 1},
    ])
    circuit = widget.to_circuit()
    assert [operation.gate for operation in circuit.operations] == ["H", "CNOT"]
    assert circuit.operations[1].controls == (0,)
    assert circuit.operations[1].targets == (1,)
    widget.canvas.operations.append(
        {"id": "cswap012", "gate": "CSWAP", "qubits": [0, 1, 2], "column": 2}
    )
    cswap = widget.to_circuit().operations[-1]
    assert cswap.controls == (0,)
    assert cswap.targets == (1, 2)

    widget.canvas.set_debug_operation("h0")
    assert widget.canvas.debug_operation_id == "h0"
    widget.canvas.set_debug_operation(None)
    widget.close()
    app.processEvents()


def test_editor_preserves_execution_order_rotate_and_roundtrips(
        tmp_path, monkeypatch):
    pytest.importorskip("PyQt6")
    from math import pi
    from PyQt6 import QtWidgets
    from quantum.core.circuit_ir import Circuit, Operation
    from quantum.ui.circuit_editor import build_editor

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    widget = build_editor(QtWidgets)
    try:
        assert widget.canvas.place_gate("RX", 1, 4)
        assert widget.canvas.place_gate("H", 0, 0)
        assert [op.gate for op in widget.to_circuit().operations] == ["H", "RX"]
        assert widget.to_circuit().operations[1].params == (pi / 2,)
        widget.undo_button.click()
        assert [op.gate for op in widget.to_circuit().operations] == ["RX"]
        widget.redo_button.click()
        assert [op.gate for op in widget.to_circuit().operations] == ["H", "RX"]

        one = Circuit("one", 1, (Operation("m", "MEASURE", (0,), classical_bits=(1,)),),
                      num_clbits=2, metadata={"label": "one wire"})
        widget.canvas.set_circuit(one)
        assert not widget.canvas.place_gate("CCX", 0, 0)
        assert widget.to_circuit() == one
        json_path = tmp_path / "circuit.json"
        widget.save_circuit(json_path)
        widget.undo_button.click()
        assert widget.to_circuit().num_qubits == 3
        widget.open_circuit(json_path)
        assert widget.to_circuit() == one

        qasm_path = tmp_path / "circuit.qasm"
        widget.save_circuit(qasm_path, qasm=True)
        widget.open_circuit(qasm_path)
        assert widget.to_circuit().operations[0].classical_bits == (1,)
        bad_path = tmp_path / "bad.qasm"
        bad_path.write_text("OPENQASM 3.0; qubit[1] q; while (true) { x q[0]; }",
                            encoding="utf-8")
        before = widget.to_circuit()
        with pytest.raises(ValueError):
            widget.open_circuit(bad_path)
        assert widget.to_circuit() == before
    finally:
        widget.close()
        app.processEvents()


def test_desktop_prevents_closing_during_quantum_job(tmp_path, monkeypatch):
    pytest.importorskip("PyQt6")
    from PyQt6 import QtWidgets
    from wengold.desktop import build_state
    from wengold.native import build_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = build_window(build_state(str(tmp_path)))
    studio = window.workspace.quantumPage
    assert studio.has_running_jobs() is False
    messages = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning",
                        lambda *_args: messages.append(_args[-1]))
    monkeypatch.setattr(studio, "has_running_jobs", lambda: True)
    assert window.close() is False
    assert "Quantum Studio" in messages[-1]
    monkeypatch.setattr(studio, "has_running_jobs", lambda: False)
    assert window.close()
    app.processEvents()


def test_density_visualizer_does_not_keep_stale_state_or_measurements():
    pytest.importorskip("PyQt6")
    pytest.importorskip("matplotlib")
    from PyQt6 import QtWidgets
    from quantum.ui.state_visualizer import build_state_visualizer

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    visualizer = build_state_visualizer(QtWidgets)
    try:
        visualizer.set_statevector([[1, 0], [0, 0]])
        assert visualizer._amplitudes.rowCount() == 1
        visualizer.set_probabilities({"0": 0.5, "1": 0.5})
        visualizer.set_density_matrix([[[0.5, 0], [0, 0]], [[0, 0], [0.5, 0]]])
        assert visualizer._amplitudes.rowCount() == 0
        assert visualizer.tabs.currentWidget() is visualizer._density_canvas
        assert len(visualizer._density.axes) == 2
        visualizer.set_measurements({"1": 64})
        assert visualizer._density.axes[0].get_title() == "No density matrix for this result"
        assert "64 shots" in visualizer._summary.text()
    finally:
        visualizer.close()
        app.processEvents()
