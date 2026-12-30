"""Native Linux Local AI workbench for silicon engineering disciplines.

Qt thread worker keeps slow local inference off the UI thread. The generated
artifact is always a draft. Compiler/simulator evidence is displayed separately.
"""
from __future__ import annotations

from .native_model import model_controls
from .qwen_cloud import QWEN_BACKEND
from .ai_prompts import PROFILES
from .multi_rag import MultiRAG
from .eda_flows import inspect_manifest, execute_manifest
from .ai_workbench import (generate, list_models, tool_status, validate_rtl, satya_check,
                           satya_generate_uvm, satya_run, SATYA_BACKENDS,
                           rustdv_unit_check, rustdv_simulate, test_connection)


def create_ai_tab(root, QtCore, QtGui, QtWidgets, parent=None):
    page = QtWidgets.QWidget(parent)
    page.setObjectName("localAiWorkbench")
    outer = QtWidgets.QVBoxLayout(page)
    outer.setSpacing(8)

    row = QtWidgets.QHBoxLayout()
    backend, endpoint, model, presets = model_controls(
        QtCore, QtWidgets, "ai", discoverable=True, dhir=True)
    discover = QtWidgets.QPushButton("Connect / Models")
    discover.setObjectName("aiConnect")
    roundtrip = QtWidgets.QPushButton("Test Inference")
    roundtrip.setObjectName("aiTestInference")
    row.addWidget(QtWidgets.QLabel("Backend"))
    row.addWidget(backend)
    row.addWidget(QtWidgets.QLabel("Model endpoint"))
    row.addWidget(endpoint, 2)
    row.addWidget(QtWidgets.QLabel("Model"))
    row.addWidget(model, 2)
    row.addWidget(discover)
    row.addWidget(roundtrip)
    outer.addLayout(row)
    outer.addLayout(presets)

    mode = QtWidgets.QComboBox()
    mode.setObjectName("aiDiscipline")
    mode.addItems(list(PROFILES))
    outer.addWidget(mode)

    task = QtWidgets.QPlainTextEdit()
    task.setObjectName("aiTask")
    task.setPlaceholderText(
        "Describe an RTL block, UVM environment, PSS scenario, RustDV testbench, "
        "DFT architecture, UPF checks, physical/analog/layout verification plan…")
    task.setMaximumHeight(115)
    outer.addWidget(task)

    actions = QtWidgets.QHBoxLayout()
    generate_btn = QtWidgets.QPushButton("Generate Draft")
    generate_btn.setObjectName("aiGenerate")
    compile_btn = QtWidgets.QPushButton("Check RTL with Icarus")
    compile_btn.setObjectName("aiCheckRtl")
    satya_btn = QtWidgets.QPushButton("Check PSS with Satya")
    satya_btn.setObjectName("aiCheckSatya")
    uvm_btn = QtWidgets.QPushButton("Satya → UVM")
    uvm_btn.setObjectName("aiSatyaUvm")
    rust_btn = QtWidgets.QPushButton("RustDV Unit Tests")
    rust_btn.setObjectName("aiRustDv")
    rustsim_btn = QtWidgets.QPushButton("Run RustDV VPI")
    rustsim_btn.setObjectName("aiRustDvSimulator")
    actions.addWidget(generate_btn)
    actions.addWidget(compile_btn)
    actions.addWidget(satya_btn)
    actions.addWidget(uvm_btn)
    actions.addWidget(rust_btn)
    actions.addWidget(rustsim_btn)
    eda_btn = QtWidgets.QPushButton("Run reviewed EDA flow")
    eda_btn.setObjectName("aiRunEdaFlow")
    actions.addWidget(eda_btn)
    actions.addStretch(1)
    outer.addLayout(actions)

    pss_row = QtWidgets.QHBoxLayout()
    pss_file = QtWidgets.QLineEdit()
    pss_file.setObjectName("aiSatyaModel")
    pss_file.setPlaceholderText("Project-relative .pss, .psf or .json")
    pss_action = QtWidgets.QLineEdit()
    pss_action.setPlaceholderText("Optional root action")
    pss_seed = QtWidgets.QLineEdit("1")
    pss_seed.setMaximumWidth(100)
    pss_seed.setToolTip("Unsigned 64-bit solver seed")
    pss_operation = QtWidgets.QComboBox()
    pss_operation.setObjectName("aiSatyaOperation")
    pss_operation.addItems(["parse", "check", "solve", "gen", "backends", "demo", "run", "campaign"])
    pss_backend = QtWidgets.QComboBox()
    pss_backend.setObjectName("aiSatyaBackend")
    pss_backend.addItems(list(SATYA_BACKENDS))
    pss_run = QtWidgets.QPushButton("Run Satya")
    pss_run.setObjectName("aiSatyaRun")
    for widget in (QtWidgets.QLabel("Satya PSS"), pss_file, pss_operation, pss_backend,
                   pss_action, QtWidgets.QLabel("Seed"), pss_seed, pss_run):
        pss_row.addWidget(widget)
    outer.addLayout(pss_row)
    campaign_row = QtWidgets.QHBoxLayout()
    campaign_axes = QtWidgets.QLineEdit()
    campaign_axes.setObjectName("aiSatyaAxes")
    campaign_axes.setPlaceholderText("test.value=1,3; other.field=0,1")
    campaign_skews = QtWidgets.QLineEdit("0")
    campaign_skews.setObjectName("aiSatyaSkews")
    campaign_skews.setPlaceholderText("-2,0,2")
    campaign_tries = QtWidgets.QSpinBox()
    campaign_tries.setObjectName("aiSatyaTries")
    campaign_tries.setRange(1, 8)
    campaign_tries.setValue(4)
    for widget in (QtWidgets.QLabel("Campaign axes (; separates fields)"), campaign_axes,
                   QtWidgets.QLabel("Skews (us)"), campaign_skews,
                   QtWidgets.QLabel("Tries"), campaign_tries):
        campaign_row.addWidget(widget)
    outer.addLayout(campaign_row)

    def update_campaign_controls():
        enabled = pss_operation.currentText() == "campaign"
        for widget in (campaign_axes, campaign_skews, campaign_tries):
            widget.setEnabled(enabled)
        pss_backend.setEnabled(pss_operation.currentText() == "gen")
    pss_operation.currentTextChanged.connect(lambda _: update_campaign_controls())
    update_campaign_controls()

    validation = QtWidgets.QHBoxLayout()
    testbench = QtWidgets.QLineEdit()
    testbench.setObjectName("aiTestbench")
    testbench.setPlaceholderText("Optional existing project-relative self-checking TB: tb/counter_tb.sv")
    top = QtWidgets.QLineEdit()
    top.setObjectName("aiTop")
    top.setPlaceholderText("Simulation top; RustDV project path for Rust check")
    validation.addWidget(QtWidgets.QLabel("Testbench"))
    validation.addWidget(testbench, 2)
    validation.addWidget(QtWidgets.QLabel("Top"))
    validation.addWidget(top)
    outer.addLayout(validation)
    eda_row = QtWidgets.QHBoxLayout()
    manifest = QtWidgets.QLineEdit()
    manifest.setObjectName("aiEdaManifest")
    manifest.setPlaceholderText("Project-relative reviewed EDA recipe, e.g. flows/uvm.json")
    inspect_btn = QtWidgets.QPushButton("Inspect EDA recipe")
    inspect_btn.setObjectName("aiInspectEdaFlow")
    eda_row.addWidget(QtWidgets.QLabel("EDA manifest"))
    eda_row.addWidget(manifest, 1)
    eda_row.addWidget(inspect_btn)
    outer.addLayout(eda_row)

    rag_row = QtWidgets.QHBoxLayout()
    rag_manifest = QtWidgets.QLineEdit()
    rag_manifest.setObjectName("aiRagManifest")
    rag_manifest.setPlaceholderText("Optional project-relative manifest, e.g. multi-rag.json")
    rag_preview = QtWidgets.QPushButton("Preview Multi-RAG context")
    rag_preview.setObjectName("aiRagPreview")
    rag_row.addWidget(QtWidgets.QLabel("Multi-RAG"))
    rag_row.addWidget(rag_manifest, 1)
    rag_row.addWidget(rag_preview)
    outer.addLayout(rag_row)

    preview = QtWidgets.QPlainTextEdit()
    preview.setObjectName("aiArtifactPreview")
    preview.setPlaceholderText("AI output appears here as DRAFT; review before use.")
    preview.setFont(QtGui.QFont("DejaVu Sans Mono", 10))
    outer.addWidget(preview, 3)
    evidence = QtWidgets.QPlainTextEdit()
    evidence.setObjectName("aiEvidence")
    evidence.setReadOnly(True)
    evidence.setPlaceholderText("Tool evidence and connection status; no fabricated signoff.")
    outer.addWidget(evidence, 1)
    status = QtWidgets.QLabel("No model inference has run")
    status.setObjectName("aiStatus")
    outer.addWidget(status)

    class Worker(QtCore.QObject):
        finished = QtCore.pyqtSignal(object)
        failed = QtCore.pyqtSignal(str)

        def __init__(self, op, values):
            super().__init__()
            self.op, self.values = op, values

        @QtCore.pyqtSlot()
        def run(self):
            try:
                if self.op == "connect":
                    result = {"models": list_models(*self.values)}
                elif self.op == "roundtrip":
                    result = test_connection(*self.values)
                elif self.op == "generate":
                    rag = self.values[8]
                    options = {"project_root": self.values[5], "rag_manifest": rag} if rag else {}
                    result = generate(*self.values[:5], **options)
                    if self.values[0] == "RTL Design" and not rag:
                        result["validation"] = validate_rtl(
                            result["text"], self.values[5], self.values[6], self.values[7])
                elif self.op == "rag_preview":
                    result = MultiRAG.load(self.values[0], self.values[1]).retrieve(self.values[2])
                elif self.op == "validate":
                    result = validate_rtl(*self.values)
                elif self.op == "satya":
                    result = satya_check(*self.values)
                elif self.op == "satya_uvm":
                    result = satya_generate_uvm(*self.values)
                elif self.op == "satya_run":
                    path, model, operation, output, action, seed, options = self.values
                    result = satya_run(path, model, operation, backend=output,
                                       action=action, seed=seed, **options)
                elif self.op == "rustdv":
                    result = rustdv_unit_check(*self.values)
                elif self.op == "rustdv_sim":
                    result = rustdv_simulate(*self.values)
                elif self.op == "eda_inspect":
                    result = inspect_manifest(*self.values)
                elif self.op == "eda_run":
                    result = execute_manifest(*self.values)
                else:
                    raise ValueError("unknown workbench operation")
                self.finished.emit(result)
            except Exception as exc:
                self.failed.emit(f"{type(exc).__name__}: {exc}")

    state = {"draft": None, "busy": False, "thread": None, "worker": None}
    page.aiState = state

    buttons = (discover, roundtrip, generate_btn, compile_btn, satya_btn, uvm_btn,
               rust_btn, rustsim_btn, eda_btn, inspect_btn, rag_preview, pss_run)

    def perform(op, values):
        if state["busy"]:
            status.setText("An AI or tool check is still running")
            return
        state["busy"] = True
        for btn in buttons:
            btn.setEnabled(False)
        cloud = op in ("roundtrip", "generate") and backend.currentText() == QWEN_BACKEND
        status.setText("Running " + op + (" using Alibaba Cloud…" if cloud else " locally…"))
        thread = QtCore.QThread(page)
        worker = Worker(op, values)
        state["thread"], state["worker"] = thread, worker
        worker.moveToThread(thread)
        thread.started.connect(worker.run)

        def completed(result):
            import json
            if op == "connect":
                model.clear()
                model.addItems(result["models"])
                if not result["models"]:
                    evidence.setPlainText("Server replied but reports zero models.")
                else:
                    evidence.setPlainText("Local server models: " + ", ".join(result["models"]))
            elif op in ("satya_uvm", "satya_run") and result.get("generated"):
                preview.setPlainText(result["code"])
                report = {k: v for k, v in result.items() if k != "code"}
                evidence.setPlainText(json.dumps(report, indent=2))
            elif op == "satya_run" and ("trace" in result or "artifacts" in result):
                report = dict(result)
                if "trace" in result:
                    preview.setPlainText(report.pop("trace"))
                else:
                    preview.setPlainText(result["artifacts"]["manifest.json"]["code"])
                    report["artifacts"] = {
                        name: {k: v for k, v in artifact.items() if k != "code"}
                        for name, artifact in result["artifacts"].items()
                    }
                evidence.setPlainText(json.dumps(report, indent=2))
            elif op == "generate":
                state["draft"] = result
                preview.setPlainText(result["text"])
                report = {"validation": result["validation"]}
                if "retrieval" in result:
                    report["retrieval"] = result["retrieval"]
                evidence.setPlainText(
                    "AI-GENERATED DRAFT | " + result["model"] + " | sha256 " +
                    result["sha256"] + "\n" + json.dumps(report, indent=2))
                if isinstance(result.get("validation"), dict):
                    if result["validation"]["status"] == "simulation_completed":
                        status.setText("Simulation completed; testbench quality and signoff not proven")
                    elif result["validation"]["status"] == "failed":
                        status.setText("Generated RTL FAILED an independent check")
            else:
                evidence.setPlainText(json.dumps(result, indent=2))
            if op != "generate" or not isinstance(result.get("validation"), dict) or result["validation"]["status"] not in ("simulation_completed", "failed"):
                status.setText(op + " completed; consult actual evidence and limits")
            finish()

        def error(message):
            evidence.setPlainText("NO RESULT: " + message)
            status.setText("Operation failed; no valid evidence")
            finish()

        def finish():
            state["busy"] = False
            for btn in buttons:
                btn.setEnabled(True)
            thread.quit()

        worker.finished.connect(completed)
        worker.failed.connect(error)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    discover.clicked.connect(lambda: perform("connect", (backend.currentText(),
                                                         endpoint.text().strip())))
    roundtrip.clicked.connect(lambda: perform(
        "roundtrip", (backend.currentText(), endpoint.text().strip(), model.currentText().strip())))
    generate_btn.clicked.connect(lambda: perform(
        "generate", (mode.currentText(), task.toPlainText(), backend.currentText(),
                     endpoint.text().strip(), model.currentText().strip(),
                     root, testbench.text().strip(), top.text().strip(),
                     rag_manifest.text().strip())))
    rag_preview.clicked.connect(lambda: perform(
        "rag_preview", (root, rag_manifest.text().strip() or "multi-rag.json",
                        task.toPlainText())))

    def check_rtl():
        if mode.currentText() != "RTL Design":
            evidence.setPlainText(
                "Icarus gate applies only to standalone RTL. UVM, PSS, RustDV, "
                "analog, DFT, layout and physical outputs require their own tools.")
            return
        if not preview.toPlainText().strip():
            evidence.setPlainText("No draft RTL")
            return
        perform("validate", (preview.toPlainText(), root, testbench.text().strip(),
                             top.text().strip()))

    compile_btn.clicked.connect(check_rtl)

    def pss_path():
        return pss_file.text().strip() or testbench.text().strip()

    def run_pss():
        try:
            seed = int(pss_seed.text().strip())
        except ValueError:
            evidence.setPlainText("Satya seed must be an unsigned 64-bit integer.")
            return
        options = {}
        if pss_operation.currentText() == "campaign":
            try:
                options = {"axes": tuple(a.strip() for a in campaign_axes.text().split(";") if a.strip()),
                           "skews": tuple(int(v.strip()) for v in campaign_skews.text().split(",")),
                           "tries": campaign_tries.value()}
            except ValueError:
                evidence.setPlainText("Campaign skews must be comma-separated integers.")
                return
        perform("satya_run", (root, pss_path(), pss_operation.currentText(),
                              pss_backend.currentText(), pss_action.text().strip(), seed, options))

    pss_run.clicked.connect(run_pss)

    def check_pss():
        if mode.currentText() != "Portable Stimulus / Satya":
            evidence.setPlainText("Choose Portable Stimulus / Satya first.")
            return
        perform("satya", (root, pss_path()))

    satya_btn.clicked.connect(check_pss)
    uvm_btn.clicked.connect(lambda: perform("satya_uvm", (root, pss_path())))
    rust_btn.clicked.connect(lambda: perform("rustdv", (root, top.text().strip())))
    rustsim_btn.clicked.connect(lambda: perform("rustdv_sim",
                                               (root, top.text().strip(), "icarus")))
    inspect_btn.clicked.connect(lambda: perform("eda_inspect", (root, manifest.text().strip())))

    def run_eda():
        if not manifest.text().strip():
            evidence.setPlainText("Select an existing, reviewed project-relative EDA manifest.")
            return
        answer = QtWidgets.QMessageBox.question(
            page, "Execute project EDA recipe",
            "This will execute the executable and arguments declared in the selected "
            "project manifest. Only run reviewed, trusted manifests. Continue?")
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        perform("eda_run", (root, manifest.text().strip()))

    eda_btn.clicked.connect(run_eda)
    page.aiPreview = preview
    page.aiEvidence = evidence
    page.aiStatus = status
    page.aiTools = tool_status()
    return page
