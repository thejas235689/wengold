"""PyQt6 drag-and-drop quantum circuit editor and gate-by-gate debugger."""
from __future__ import annotations

import json
from pathlib import Path
import uuid
from copy import deepcopy
from math import isfinite, pi

from quantum.core.circuit_ir import Circuit, NOISE_CHANNELS, Operation, validate_circuit
from quantum.core.openqasm3 import export_openqasm3, import_openqasm3


_MAX_EDITOR_QUBITS = 20
_MAX_EDITOR_OPERATIONS = 512
_MAX_DOCUMENT_BYTES = 2 * 1024 * 1024
_ROTATIONS = {"RX", "RY", "RZ", "RXX", "RYY", "RZZ"}
_NOISE_LABELS = {"BIT_FLIP": "BF", "PHASE_FLIP": "PF", "DEPOLARIZING": "DP",
                 "AMPLITUDE_DAMPING": "AD", "PHASE_DAMPING": "PD"}


def _read_project(path):
    path = Path(path)
    with path.open("rb") as handle:
        payload = handle.read(_MAX_DOCUMENT_BYTES + 1)
    if len(payload) > _MAX_DOCUMENT_BYTES:
        raise ValueError("circuit document exceeds 2 MiB")
    source = payload.decode("utf-8")
    if path.suffix.lower() == ".qasm":
        return import_openqasm3(source, circuit_id=path.stem)
    if path.suffix.lower() != ".json":
        raise ValueError("select an OpenQASM .qasm or WENGOLD .json circuit")
    document = json.loads(source)
    if not isinstance(document, dict):
        raise ValueError("circuit document must be a JSON object")
    return Circuit.from_dict(document)


def build_editor(QtWidgets):
    from PyQt6 import QtCore, QtGui
    from quantum.service.trajectory import MAX_SEED, MAX_SHOT, ShotTrajectory
    from quantum.service.job_worker import make_request
    from quantum.service.debugger import ProviderShotTrace, compare_statevectors
    from quantum.ui.amplitudes import build_amplitude_table, populate_amplitude_table
    from quantum.ui.process_job import ProcessJob

    gate_arity = {
        "H": 1, "X": 1, "Y": 1, "Z": 1, "S": 1, "SDG": 1, "T": 1, "TDG": 1,
        "RX": 1, "RY": 1, "RZ": 1, "CNOT": 2, "CZ": 2,
        "SWAP": 2, "CCX": 3, "CSWAP": 3, "MEASURE": 1,
    }

    gate_arity.update({gate: 1 for gate in NOISE_CHANNELS})

    class GateButton(QtWidgets.QPushButton):
        def __init__(self, gate, parent=None):
            super().__init__(gate, parent)
            self.gate = gate
            self._press_pos = None

        def mousePressEvent(self, event):
            if event.button() == QtCore.Qt.MouseButton.LeftButton:
                self._press_pos = event.position().toPoint()
            super().mousePressEvent(event)

        def mouseMoveEvent(self, event):
            if (self._press_pos is not None
                    and event.buttons() & QtCore.Qt.MouseButton.LeftButton
                    and (event.position().toPoint() - self._press_pos).manhattanLength()
                    >= QtWidgets.QApplication.startDragDistance()):
                mime = QtCore.QMimeData()
                mime.setText(self.gate)
                drag = QtGui.QDrag(self)
                drag.setMimeData(mime)
                drag.exec(QtCore.Qt.DropAction.CopyAction)
                self._press_pos = None
            super().mouseMoveEvent(event)

    class CircuitCanvas(QtWidgets.QGraphicsView):
        def __init__(self, parent=None):
            self.scene = QtWidgets.QGraphicsScene(parent)
            super().__init__(self.scene, parent)
            self.setAcceptDrops(True)
            self.num_qubits = 3
            self.operations = []
            self.num_clbits = 3
            self.circuit_id = "quantum-editor"
            self.circuit_metadata = {}
            self.angle = pi / 2
            self.noise_probability = 0.1
            self.on_edit = lambda: None
            self.debug_operation_id = None
            self.setMinimumSize(650, 320)
            self.setSceneRect(0, 0, 980, 280)
            self.render_circuit()

        def dragEnterEvent(self, event):
            if event.mimeData().hasText() and event.mimeData().text().upper() in gate_arity:
                event.acceptProposedAction()

        def dragMoveEvent(self, event):
            event.acceptProposedAction()

        def _operands(self, gate, anchor):
            arity = gate_arity[gate]
            if arity == 1:
                return [anchor]
            candidates = [q for q in range(self.num_qubits) if q != anchor]
            if gate == "CNOT":
                return [candidates[0], anchor]
            if gate == "CCX":
                return [candidates[0], candidates[1], anchor]
            if gate == "CSWAP":
                return [candidates[0], anchor, candidates[1]]
            return [anchor, candidates[0]]

        def dropEvent(self, event):
            gate = event.mimeData().text().upper()
            if gate not in gate_arity:
                event.ignore()
                return
            point = self.mapToScene(event.position().toPoint())
            anchor = max(0, min(self.num_qubits - 1, round((point.y() - 45) / 75)))
            column = max(0, round((point.x() - 100) / 95))
            if self.place_gate(gate, anchor, column):
                event.acceptProposedAction()
            else:
                event.ignore()

        def place_gate(self, gate, anchor, column):
            if (gate not in gate_arity or not 0 <= anchor < self.num_qubits
                    or gate_arity[gate] > self.num_qubits
                    or len(self.operations) >= _MAX_EDITOR_OPERATIONS):
                return False
            qubits = self._operands(gate, anchor)
            occupied = {item["column"] for item in self.operations
                        if set(qubits).intersection(item["qubits"])}
            column = min(_MAX_EDITOR_OPERATIONS, max(0, column))
            while column in occupied:
                column += 1
            self.on_edit()
            self.operations.append({
                "id": uuid.uuid4().hex, "gate": gate, "qubits": qubits,
                "column": column, "params": ((self.angle,) if gate in _ROTATIONS else
                           (self.noise_probability,) if gate in NOISE_CHANNELS else ()),
            })
            if gate == "MEASURE":
                self.num_clbits = max(self.num_clbits, anchor + 1)
            self.debug_operation_id = None
            self.render_circuit()
            return True

        def capture(self):
            return self.num_qubits, self.num_clbits, self.circuit_id, deepcopy(
                (self.operations, self.circuit_metadata))

        def restore(self, snapshot):
            self.num_qubits, self.num_clbits, self.circuit_id, data = snapshot
            self.operations, self.circuit_metadata = deepcopy(data)
            self.set_debug_operation(None)

        def set_circuit(self, circuit):
            if (circuit.num_qubits > _MAX_EDITOR_QUBITS
                    or len(circuit.operations) > _MAX_EDITOR_OPERATIONS):
                raise ValueError("editor limit: 20 qubits and 512 operations")
            validate_circuit(circuit)
            operations = [{
                "id": op.id, "gate": op.gate.upper(), "column": i,
                "qubits": [*op.controls, *op.targets], "op": op,
            } for i, op in enumerate(circuit.operations)]
            self.on_edit()
            self.operations = operations
            self.num_qubits = circuit.num_qubits
            self.num_clbits = circuit.num_clbits
            self.circuit_id = circuit.circuit_id
            self.circuit_metadata = deepcopy(circuit.metadata)
            self.set_debug_operation(None)

        def to_circuit(self):
            operations = []
            for item in sorted(self.operations, key=lambda entry: entry["column"]):
                gate, qubits = item["gate"], item["qubits"]
                if "op" in item:
                    op = deepcopy(item["op"])
                elif gate == "CNOT":
                    op = Operation(item["id"], gate, targets=(qubits[1],), controls=(qubits[0],))
                elif gate == "CCX":
                    op = Operation(item["id"], gate, targets=(qubits[2],),
                                   controls=(qubits[0], qubits[1]))
                elif gate == "CSWAP":
                    op = Operation(item["id"], gate, targets=(qubits[1], qubits[2]),
                                   controls=(qubits[0],))
                elif gate in {"CZ", "SWAP"}:
                    op = Operation(item["id"], gate, targets=tuple(qubits))
                elif gate == "MEASURE":
                    op = Operation(item["id"], gate, targets=(qubits[0],),
                                   classical_bits=(qubits[0],))
                else:
                    params = item.get("params", ())
                    if any(not isfinite(value) for value in params):
                        raise ValueError("operation parameter must be finite")
                    op = Operation(item["id"], gate, targets=(qubits[0],), params=params)
                operations.append(op)
            circuit = Circuit(self.circuit_id, self.num_qubits, tuple(operations),
                              num_clbits=self.num_clbits, metadata=deepcopy(self.circuit_metadata))
            validate_circuit(circuit)
            return circuit

        def set_debug_operation(self, operation_id):
            self.debug_operation_id = operation_id
            self.render_circuit()

        def render_circuit(self):
            self.scene.clear()
            width = max(980, 200 + 95 * max((item["column"] for item in self.operations), default=0))
            self.setSceneRect(0, 0, width, max(280, 85 + 75 * (self.num_qubits - 1)))
            for qubit in range(self.num_qubits):
                y = 45 + qubit * 75
                self.scene.addText(f"q[{qubit}]").setPos(8, y - 13)
                self.scene.addLine(65, y, width - 30, y)
            for item in self.operations:
                x = 100 + item["column"] * 95
                gate, qubits = item["gate"], item["qubits"]
                ys = [45 + q * 75 for q in qubits]
                if len(ys) > 1:
                    self.scene.addLine(x, min(ys), x, max(ys))
                if gate in ("CNOT", "CX", "CZ"):
                    self.scene.addEllipse(x - 5, ys[0] - 5, 10, 10)
                    if gate == "CZ":
                        self.scene.addEllipse(x - 5, ys[1] - 5, 10, 10)
                    else:
                        self.scene.addEllipse(x - 11, ys[1] - 11, 22, 22)
                        self.scene.addLine(x - 8, ys[1], x + 8, ys[1])
                        self.scene.addLine(x, ys[1] - 8, x, ys[1] + 8)
                elif gate in ("CCX", "TOFFOLI"):
                    for y in ys[:2]:
                        self.scene.addEllipse(x - 5, y - 5, 10, 10)
                    self.scene.addEllipse(x - 11, ys[2] - 11, 22, 22)
                    self.scene.addLine(x - 8, ys[2], x + 8, ys[2])
                    self.scene.addLine(x, ys[2] - 8, x, ys[2] + 8)
                elif gate == "CSWAP":
                    self.scene.addEllipse(x - 5, ys[0] - 5, 10, 10)
                    for y in ys[1:]:
                        self.scene.addLine(x - 8, y - 8, x + 8, y + 8)
                        self.scene.addLine(x - 8, y + 8, x + 8, y - 8)
                else:
                    rect_y = ys[0] - 19
                    box = self.scene.addRect(x - 24, rect_y, 48, 38)
                    label = self.scene.addText(_NOISE_LABELS.get(gate, gate))
                    label.setPos(x - 18, rect_y + 6)
                    if gate in NOISE_CHANNELS:
                        params = item["op"].params if "op" in item else item["params"]
                        tip = f"{gate} · p = {params[0]:.6g}"
                        box.setToolTip(tip)
                        label.setToolTip(tip)
                        box.setBrush(QtGui.QBrush(QtGui.QColor("#fde68a")))
                if item["id"] == self.debug_operation_id:
                    top, bottom = min(ys) - 26, max(ys) + 26
                    highlight = self.scene.addRect(
                        x - 31, top, 62, max(52, bottom - top),
                        QtGui.QPen(QtGui.QColor("#f59e0b"), 3),
                        QtGui.QBrush(QtCore.Qt.BrushStyle.NoBrush),
                    )
                    highlight.setZValue(5)

    root = QtWidgets.QWidget()
    outer = QtWidgets.QVBoxLayout(root)
    controls = QtWidgets.QHBoxLayout()
    backend_combo = QtWidgets.QComboBox()
    for backend_name in ("qiskit", "cirq", "quest"):
        backend_combo.addItem(backend_name.upper(), backend_name)
    shots_input = QtWidgets.QSpinBox()
    shots_input.setRange(1, 1000000)
    shots_input.setValue(1024)
    run_button = QtWidgets.QPushButton("Run simulation")
    debug_button = QtWidgets.QPushButton("Build debug trace")
    cancel_button = QtWidgets.QPushButton("Cancel quantum job")
    cancel_button.setEnabled(False)
    cancel_button.setToolTip("Stop the isolated local simulator or replay process.")
    status_label = QtWidgets.QLabel("Ready — drag gates onto the circuit wires.")
    controls.addWidget(QtWidgets.QLabel("Backend"))
    controls.addWidget(backend_combo)
    controls.addWidget(QtWidgets.QLabel("Shots"))
    controls.addWidget(shots_input)
    controls.addWidget(run_button)
    controls.addWidget(debug_button)
    controls.addWidget(cancel_button)
    outer.addLayout(controls)
    file_controls = QtWidgets.QHBoxLayout()
    open_button = QtWidgets.QPushButton("Open circuit…")
    save_button = QtWidgets.QPushButton("Save JSON…")
    export_button = QtWidgets.QPushButton("Export OpenQASM…")
    undo_button = QtWidgets.QPushButton("Undo")
    redo_button = QtWidgets.QPushButton("Redo")
    angle_input = QtWidgets.QDoubleSpinBox()
    angle_input.setRange(-10000, 10000)
    angle_input.setDecimals(8)
    angle_input.setValue(pi / 2)
    angle_input.setSuffix(" rad")
    wires_input = QtWidgets.QSpinBox()
    wires_input.setRange(1, _MAX_EDITOR_QUBITS)
    wires_input.setValue(3)
    for widget in (open_button, save_button, export_button, undo_button,
                   redo_button, QtWidgets.QLabel("Wires"), wires_input,
                   QtWidgets.QLabel("New rotation"), angle_input):
        file_controls.addWidget(widget)
    outer.addLayout(file_controls)

    noise_controls = QtWidgets.QHBoxLayout()
    noise_combo = QtWidgets.QComboBox()
    for gate in sorted(NOISE_CHANNELS):
        noise_combo.addItem(gate.replace("_", " ").title(), gate)
    noise_input = QtWidgets.QDoubleSpinBox()
    noise_input.setRange(0.0, 1.0)
    noise_input.setDecimals(6)
    noise_input.setSingleStep(0.01)
    noise_input.setValue(0.1)
    noise_button = GateButton(noise_combo.currentData())
    noise_button.setText("Drag noise onto wire")
    noise_button.setToolTip("Insert an explicit channel at the chosen operation position.")
    noise_combo.currentIndexChanged.connect(
        lambda _: setattr(noise_button, "gate", noise_combo.currentData()))
    noise_controls.addWidget(QtWidgets.QLabel("Explicit noise (Qiskit / Cirq)"))
    noise_controls.addWidget(noise_combo)
    noise_controls.addWidget(QtWidgets.QLabel("Probability p"))
    noise_controls.addWidget(noise_input)
    noise_controls.addWidget(noise_button)
    noise_controls.addStretch()
    outer.addLayout(noise_controls)

    content = QtWidgets.QHBoxLayout()
    palette = QtWidgets.QVBoxLayout()
    palette.addWidget(QtWidgets.QLabel("GATE LIBRARY"))
    for gate in gate_arity:
        if gate not in NOISE_CHANNELS:
            palette.addWidget(GateButton(gate))
    palette.addStretch(1)
    canvas = CircuitCanvas()
    angle_input.valueChanged.connect(lambda value: setattr(canvas, "angle", value))
    noise_input.valueChanged.connect(lambda value: setattr(canvas, "noise_probability", value))
    content.addLayout(palette)

    tabs = QtWidgets.QTabWidget()
    tabs.addTab(canvas, "Circuit")
    try:
        from quantum.ui.state_visualizer import build_state_visualizer
        state_visualizer = build_state_visualizer(QtWidgets)
    except ImportError:
        state_visualizer = QtWidgets.QWidget()
        state_layout = QtWidgets.QVBoxLayout(state_visualizer)
        state_layout.addWidget(QtWidgets.QLabel(
            "Install the quantum extra to enable Bloch sphere and Q-sphere plots."
        ))
        amplitude_table = build_amplitude_table(QtWidgets)
        state_layout.addWidget(amplitude_table)
        norm_label = QtWidgets.QLabel("No pure statevector.")
        state_layout.addWidget(norm_label)

        def fallback_state(state):
            norm, rows = populate_amplitude_table(QtWidgets, amplitude_table, state)
            norm_label.setText(f"||ψ|| = {norm:.8g} · {rows} amplitude rows (up to 64)")

        def fallback_clear(_):
            amplitude_table.setRowCount(0)
            norm_label.setText("No pure statevector for this result.")

        state_visualizer.set_statevector = fallback_state
        state_visualizer.set_measurements = fallback_clear
        state_visualizer.set_probabilities = fallback_clear
        state_visualizer.set_density_matrix = fallback_clear
        state_visualizer.show_amplitudes = lambda: None
        state_visualizer._amplitudes = amplitude_table
    tabs.addTab(state_visualizer, "State Visualizer")
    content.addWidget(tabs, 1)
    outer.addLayout(content, 1)

    debug_panel = QtWidgets.QGroupBox("QUANTUM DEBUGGER")
    debug_layout = QtWidgets.QVBoxLayout(debug_panel)
    debug_summary = QtWidgets.QLabel("Build a trace to inspect each gate boundary.")
    debug_summary.setWordWrap(True)
    replay_controls = QtWidgets.QHBoxLayout()
    seed_input = QtWidgets.QSpinBox()
    seed_input.setRange(0, MAX_SEED)
    seed_input.setValue(7)
    shot_input = QtWidgets.QSpinBox()
    shot_input.setRange(1, MAX_SHOT)
    replay_button = QtWidgets.QPushButton("Replay shot")
    provider_button = QtWidgets.QPushButton("Capture Aer shot")
    provider_button.setToolTip("Execute a separate seeded Qiskit Aer shot with actual collapsed quantum state snapshots; final classical bits only.")
    replay_button.setToolTip(
        "Noiseless WENGOLD projective model; not a shot from the selected simulator"
    )
    show_gate_button = QtWidgets.QPushButton("Show highlighted gate")
    show_gate_button.setEnabled(False)
    replay_controls.addWidget(QtWidgets.QLabel("Replay / capture seed"))
    replay_controls.addWidget(seed_input)
    replay_controls.addWidget(QtWidgets.QLabel("Shot #"))
    replay_controls.addWidget(shot_input)
    replay_controls.addWidget(replay_button)
    replay_controls.addWidget(provider_button)
    replay_controls.addWidget(show_gate_button)
    replay_controls.addStretch()
    step_controls = QtWidgets.QHBoxLayout()
    previous_button = QtWidgets.QPushButton("◀ Previous")
    next_button = QtWidgets.QPushButton("Next ▶")
    step_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
    step_slider.setRange(0, 0)
    step_slider.setEnabled(False)
    previous_button.setEnabled(False)
    next_button.setEnabled(False)
    step_controls.addWidget(previous_button)
    step_controls.addWidget(step_slider, 1)
    step_controls.addWidget(next_button)
    debug_layout.addLayout(replay_controls)
    debug_layout.addWidget(debug_summary)
    debug_layout.addLayout(step_controls)
    comparison_controls = QtWidgets.QHBoxLayout()
    comparison_baseline = QtWidgets.QSpinBox()
    comparison_baseline.setObjectName("quantumCompareBaselineStep")
    comparison_baseline.setRange(0, 0)
    comparison_baseline.setPrefix("Reference step ")
    comparison_baseline.setEnabled(False)
    compare_button = QtWidgets.QPushButton("Compare reference vs current")
    compare_button.setObjectName("quantumCompareSnapshots")
    compare_button.setEnabled(False)
    inspect_button = QtWidgets.QPushButton("Inspect amplitudes")
    inspect_button.setEnabled(False)
    comparison_result = QtWidgets.QLabel("Build a pure-state trace to compare snapshots.")
    comparison_result.setObjectName("quantumComparisonResult")
    comparison_result.setWordWrap(True)
    for widget in (comparison_baseline, compare_button, inspect_button, comparison_result):
        comparison_controls.addWidget(widget)
    debug_layout.addLayout(comparison_controls)
    outer.addWidget(debug_panel)
    outer.addWidget(status_label)

    root._workers = []
    root.debug_trace = None

    def any_worker_running():
        return bool(root._workers)

    undo_stack, redo_stack = [], []

    def sync_history():
        undo_button.setEnabled(bool(undo_stack))
        redo_button.setEnabled(bool(redo_stack))
        with QtCore.QSignalBlocker(wires_input):
            wires_input.setValue(canvas.num_qubits)

    def stale_trace():
        root.debug_trace = None
        step_slider.setEnabled(False)
        previous_button.setEnabled(False)
        next_button.setEnabled(False)
        show_gate_button.setEnabled(False)
        debug_summary.setText("Build a trace to inspect the current circuit.")
        comparison_baseline.setEnabled(False)
        compare_button.setEnabled(False)
        inspect_button.setEnabled(False)
        comparison_result.setText("Build a pure-state trace to compare snapshots.")

    def remember():
        undo_stack.append(canvas.capture())
        del undo_stack[:-32]
        redo_stack.clear()
        sync_history()
        stale_trace()

    def restore_from(source, destination):
        if any_worker_running() or not source:
            return
        destination.append(canvas.capture())
        canvas.restore(source.pop())
        stale_trace()
        sync_history()

    def resize_wires(count):
        if any_worker_running() or any(
                q >= count for item in canvas.operations for q in item["qubits"]):
            status_label.setText("Cannot remove a wire that has gates or belongs to a running job.")
            sync_history()
            return
        if count == canvas.num_qubits:
            return
        remember()
        canvas.num_qubits = count
        canvas.set_debug_operation(None)
        sync_history()

    canvas.on_edit = remember
    wires_input.valueChanged.connect(resize_wires)
    sync_history()
    undo_button.clicked.connect(lambda: restore_from(undo_stack, redo_stack))
    redo_button.clicked.connect(lambda: restore_from(redo_stack, undo_stack))
    shortcuts = []
    for key, callback in ((QtGui.QKeySequence.StandardKey.Undo, undo_button.click),
                          (QtGui.QKeySequence.StandardKey.Redo, redo_button.click)):
        shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), root)
        shortcut.activated.connect(callback)
        shortcuts.append(shortcut)
    root._edit_shortcuts = shortcuts

    def open_path(path):
        if any_worker_running():
            raise ValueError("wait for the current quantum job before opening a circuit")
        canvas.set_circuit(_read_project(path))
        sync_history()
        status_label.setText("Circuit opened.")
        tabs.setCurrentWidget(canvas)

    def save_path(path, *, qasm=False):
        circuit = canvas.to_circuit()
        text = export_openqasm3(circuit) if qasm else circuit.to_json()
        result = Path(path)
        save_file = QtCore.QSaveFile(str(result))
        if not save_file.open(QtCore.QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(save_file.errorString())
        encoded = (text.rstrip() + "\n").encode("utf-8")
        if save_file.write(encoded) != len(encoded):
            save_file.cancelWriting()
            raise OSError(save_file.errorString())
        if not save_file.commit():
            raise OSError(save_file.errorString())
        status_label.setText("Circuit saved.")

    def choose_file(save=False, qasm=False):
        if save:
            extension = ".qasm" if qasm else ".json"
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                root, "Save quantum circuit", f"circuit{extension}",
                "OpenQASM (*.qasm)" if qasm else "Circuit projects (*.json)")
            if path and not Path(path).suffix:
                path += extension
        else:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                root, "Open quantum circuit", "", "Circuit files (*.json *.qasm)")
        if not path:
            return
        try:
            save_path(path, qasm=qasm) if save else open_path(path)
        except (OSError, ValueError) as exc:
            status_label.setText(f"Circuit file error: {exc}")

    open_button.clicked.connect(lambda: choose_file())
    save_button.clicked.connect(lambda: choose_file(save=True))
    export_button.clicked.connect(lambda: choose_file(save=True, qasm=True))

    def finish_job(worker):
        if worker not in root._workers:
            return
        root._workers.remove(worker)
        cancel_button.setEnabled(False)
        backend_combo.setEnabled(True)
        shots_input.setEnabled(True)
        run_button.setEnabled(True)
        noise_combo.setEnabled(True)
        noise_input.setEnabled(True)
        noise_button.setEnabled(True)
        debug_button.setEnabled(True)
        replay_button.setEnabled(True)
        provider_button.setEnabled(backend_combo.currentData() == "qiskit")
        seed_input.setEnabled(True)
        shot_input.setEnabled(True)
        open_button.setEnabled(True)
        wires_input.setEnabled(True)
        canvas.setAcceptDrops(True)
        available = root.debug_trace is not None
        comparison_baseline.setEnabled(available)
        compare_button.setEnabled(available)
        inspect_button.setEnabled(available)
        sync_history()
        worker.deleteLater()

    def protect_circuit():
        cancel_button.setEnabled(True)
        comparison_baseline.setEnabled(False)
        compare_button.setEnabled(False)
        inspect_button.setEnabled(False)
        backend_combo.setEnabled(False)
        shots_input.setEnabled(False)
        noise_combo.setEnabled(False)
        noise_input.setEnabled(False)
        noise_button.setEnabled(False)
        replay_button.setEnabled(False)
        provider_button.setEnabled(False)
        seed_input.setEnabled(False)
        shot_input.setEnabled(False)
        open_button.setEnabled(False)
        wires_input.setEnabled(False)
        canvas.setAcceptDrops(False)
        undo_button.setEnabled(False)
        redo_button.setEnabled(False)

    def cancel_active_job():
        if (not root._workers or not cancel_button.isEnabled()
                or not root._workers[0].can_cancel()):
            return
        cancel_button.setEnabled(False)
        status_label.setText("Cancelling local quantum job…")
        root._workers[0].cancel()

    def show_debug_step(step):
        trace = root.debug_trace
        if trace is None or not trace.snapshots:
            return
        snapshot = trace.snapshot(int(step))
        comparison_result.setText("Choose a reference step and compare.")
        canvas.set_debug_operation(snapshot.operation_id)
        state_visualizer.set_statevector(snapshot.statevector)
        if snapshot.step == 0:
            delta_text = "Initial state; no previous gate"
        else:
            previous = trace.snapshot(snapshot.step - 1)
            keys = set(previous.probabilities) | set(snapshot.probabilities)
            delta = sum(abs(snapshot.probabilities.get(k, 0.0)
                            - previous.probabilities.get(k, 0.0)) for k in keys)
            delta_text = f"Probability L1 change vs previous step: {delta:.6f}"
        operation = snapshot.operation_id or "—"
        duration = (f"{snapshot.execution_time_ms:.3f} ms"
                    if snapshot.execution_time_ms is not None else "n/a")
        evidence = ""
        if isinstance(trace, ShotTrajectory):
            evidence = (
                f"\nIdeal replay · seed {trace.seed} · shot {trace.shot} · "
                f"c[n-1:0] = {snapshot.classical_display or '—'}"
            )
            for event in snapshot.measurements:
                target = (" (reset, not written)" if event.classical_bit is None
                          else f" → c[{event.classical_bit}]")
                evidence += (
                    f"\nq[{event.qubit}]{target} = {event.value} "
                    f"(conditional p={event.probability:.6g})"
                )
        elif isinstance(trace, ProviderShotTrace):
            evidence = (f"\nActual Aer shot capture · selected shot {trace.shot} · "
                        f"effective seed {trace.effective_seed} · final c[n-1:0] = {trace.classical_bits} "
                        "(final register, not per-boundary history)")
        else:
            evidence = (f"\nExecution: {trace.execution_mode} · "
                        f"reused cached boundaries: {trace.cache_hits}")
        debug_summary.setText(
            f"Step {snapshot.step}/{trace.num_steps} · {snapshot.gate} · "
            f"operation {operation} · backend {trace.backend} · {duration}\n{delta_text}{evidence}"
        )
        show_gate_button.setEnabled(snapshot.operation_id is not None)
        previous_button.setEnabled(snapshot.step > 0)
        next_button.setEnabled(snapshot.step < trace.num_steps)
        tabs.setCurrentWidget(state_visualizer)

    def compare_debug_steps():
        trace = root.debug_trace
        if trace is None or any_worker_running():
            return
        try:
            comparison = compare_statevectors(
                trace.snapshot(comparison_baseline.value()).statevector,
                trace.snapshot(step_slider.value()).statevector,
            )
        except (TypeError, ValueError) as exc:
            comparison_result.setText(f"Comparison failed: {exc}")
            return
        phase = comparison.global_phase_radians
        phase_text = "undefined (zero overlap)" if phase is None else f"{phase:.6g} rad"
        label = "Relative global phase" if comparison.fidelity >= 1 - 1e-10 else "Overlap phase"
        comparison_result.setText(
            f"Fidelity {comparison.fidelity:.10f} · {label} {phase_text} · "
            f"Reference norm {comparison.reference_norm:.6g} · Current norm {comparison.candidate_norm:.6g}"
        )

    def inspect_debug_amplitudes():
        if root.debug_trace is not None and not any_worker_running():
            tabs.setCurrentWidget(state_visualizer)
            state_visualizer.show_amplitudes()

    def on_slider_changed(value):
        show_debug_step(value)

    def move_step(delta):
        if root.debug_trace is not None:
            step_slider.setValue(max(0, min(root.debug_trace.num_steps,
                                            step_slider.value() + delta)))

    def launch_debug(*, replay=False, provider=False):
        if any_worker_running():
            status_label.setText("Wait for the active simulator task to finish.")
            return
        try:
            circuit = canvas.to_circuit()
        except Exception as exc:
            status_label.setText(f"Circuit validation failed: {exc}")
            return
        stale_trace()
        canvas.set_debug_operation(None)
        debug_button.setEnabled(False)
        run_button.setEnabled(False)
        status_label.setText(
            "Capturing a separate actual Aer shot…" if provider
            else "Replaying an ideal WENGOLD shot (not the selected simulator)…" if replay
            else f"Building gate-by-gate trace on {backend_combo.currentText()}…"
        )
        protect_circuit()
        worker = ProcessJob(make_request(
            "provider" if provider else "replay" if replay else "debug", circuit, backend_combo.currentData(),
            shot=shot_input.value() if replay or provider else None,
            seed=seed_input.value() if replay or provider else 7,
        ))

        def trace_ready(trace):
            root.debug_trace = trace
            step_slider.blockSignals(True)
            step_slider.setRange(0, trace.num_steps)
            step_slider.setValue(0)
            step_slider.blockSignals(False)
            step_slider.setEnabled(True)
            comparison_baseline.blockSignals(True)
            comparison_baseline.setRange(0, trace.num_steps)
            comparison_baseline.setValue(0)
            comparison_baseline.blockSignals(False)
            show_debug_step(0)
            status_label.setText(
                f"Actual Aer shot capture ready · seed {trace.effective_seed} · shot {trace.shot} · "
                f"{len(trace.snapshots)} snapshots" if isinstance(trace, ProviderShotTrace)
                else f"Ideal shot replay ready · seed {trace.seed} · shot {trace.shot} · "
                f"{len(trace.snapshots)} snapshots" if isinstance(trace, ShotTrajectory)
                else f"Debug trace ready · {trace.num_steps} gates · {len(trace.snapshots)} snapshots"
            )

        def trace_failed(message):
            root.debug_trace = None
            canvas.set_debug_operation(None)
            debug_summary.setText("Trace unavailable.")
            status_label.setText(f"Debug trace failed: {message}")

        def trace_cancelled(message):
            root.debug_trace = None
            canvas.set_debug_operation(None)
            debug_summary.setText("Trace cancelled; no new snapshots.")
            status_label.setText(message)

        worker.result_ready.connect(trace_ready)
        worker.failed.connect(trace_failed)
        worker.cancelled.connect(trace_cancelled)
        worker.finished.connect(lambda: finish_job(worker))
        root._workers.append(worker)
        worker.start()

    def launch_simulation():
        if any_worker_running():
            status_label.setText("A simulation or debug trace is already running.")
            return
        try:
            circuit = canvas.to_circuit()
        except Exception as exc:
            status_label.setText(f"Circuit validation failed: {exc}")
            return
        worker = ProcessJob(make_request(
            "simulation", circuit, backend_combo.currentData(), shots=shots_input.value(),
        ))
        run_button.setEnabled(False)
        debug_button.setEnabled(False)
        status_label.setText(f"Running on {backend_combo.currentText()}…")
        protect_circuit()

        def show_result(result):
            stale_trace()
            canvas.set_debug_operation(None)
            if result.statevector is not None:
                state_visualizer.set_statevector(result.statevector)
            elif result.counts:
                state_visualizer.set_measurements(result.counts)
            elif result.probabilities:
                state_visualizer.set_probabilities(result.probabilities)
                if result.density_matrix is not None:
                    state_visualizer.set_density_matrix(result.density_matrix)
            tabs.setCurrentWidget(state_visualizer)
            duration = result.execution_time_ms
            duration_text = f"{duration:.2f} ms" if duration is not None else "time unavailable"
            shot_text = (f"{result.shots} shots" if result.shots is not None else
                         "statevector" if result.statevector is not None else
                         "density matrix + probabilities" if result.density_matrix is not None
                         else "exact probabilities only")
            status_label.setText(
                f"{result.backend} {result.status} · {duration_text} · {shot_text}"
            )

        def show_error(message):
            status_label.setText(f"Simulation failed: {message}")

        worker.result_ready.connect(show_result)
        worker.failed.connect(show_error)
        worker.cancelled.connect(
            lambda message: status_label.setText(message + " Previous result retained, if any."))
        worker.finished.connect(lambda: finish_job(worker))
        root._workers.append(worker)
        worker.start()

    compare_button.clicked.connect(compare_debug_steps)
    inspect_button.clicked.connect(inspect_debug_amplitudes)
    comparison_baseline.valueChanged.connect(lambda _: comparison_result.setText("Choose a reference step and compare."))
    cancel_button.clicked.connect(cancel_active_job)
    run_button.clicked.connect(launch_simulation)
    debug_button.clicked.connect(lambda: launch_debug())
    replay_button.clicked.connect(lambda: launch_debug(replay=True))
    provider_button.clicked.connect(lambda: launch_debug(provider=True))
    backend_combo.currentIndexChanged.connect(lambda _: provider_button.setEnabled(
        not any_worker_running() and backend_combo.currentData() == "qiskit"))
    show_gate_button.clicked.connect(lambda: tabs.setCurrentWidget(canvas))
    previous_button.clicked.connect(lambda: move_step(-1))
    next_button.clicked.connect(lambda: move_step(1))
    step_slider.valueChanged.connect(on_slider_changed)

    root.has_running_jobs = any_worker_running
    root.open_circuit = open_path
    root.save_circuit = save_path
    root.wires_input = wires_input
    root.undo_button = undo_button
    root.redo_button = redo_button
    root.canvas = canvas
    root.noise_combo, root.noise_input, root.noise_button = noise_combo, noise_input, noise_button
    root.to_circuit = canvas.to_circuit
    root.state_visualizer = state_visualizer
    root.set_statevector = state_visualizer.set_statevector
    root.cancel_button = cancel_button
    root.cancel_active_job = cancel_active_job
    root.run_button = run_button
    root.debug_button = debug_button
    root.backend_combo = backend_combo
    root.status_label = status_label
    root.run_simulation = launch_simulation
    root.run_debug_trace = launch_debug
    root.replay_button = replay_button
    root.provider_button = provider_button
    root.replay_seed_input = seed_input
    root.replay_shot_input = shot_input
    root.show_replay_gate_button = show_gate_button
    root.debug_slider = step_slider
    root.debug_summary = debug_summary
    root.comparison_baseline = comparison_baseline
    root.compare_button = compare_button
    root.comparison_result = comparison_result
    root.amplitude_table = state_visualizer._amplitudes
    root.inspect_amplitudes_button = inspect_button
    root.debug_previous_button = previous_button
    root.debug_next_button = next_button
    return root
