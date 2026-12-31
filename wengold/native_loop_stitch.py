"""Native Loop & Stitch review controls, isolated from existing workspaces."""
from __future__ import annotations

import copy
import json


def make_loop_stitch_panel(root, current_state, QtCore, QtWidgets, alert):
    from .verification.manifest_agents import review_manifests, run_reviewed_manifests
    from .verification.orchestration import (
        AgentReport, AgentStatus, AgentTask, LoopPolicy, LoopStitchCoordinator,
    )
    from .verification.repair_agents import RepairProposalAgent, approve_candidate_copy

    panel = QtWidgets.QGroupBox("Loop & Stitch · reviewed tool agents")
    panel.setObjectName("loopStitchPanel")
    layout = QtWidgets.QVBoxLayout(panel)

    def row(*widgets):
        line = QtWidgets.QHBoxLayout()
        for widget in widgets:
            line.addWidget(widget)
        layout.addLayout(line)

    def button(text, name):
        btn = QtWidgets.QPushButton(text)
        btn.setObjectName(name)
        return btn

    iterations = QtWidgets.QSpinBox()
    iterations.setObjectName("loopStitchMaxIterations")
    iterations.setRange(1, 10)
    iterations.setValue(3)
    preview = button("Run Loop & Stitch Preview", "runLoopStitchPreview")
    row(QtWidgets.QLabel("Preview iterations"), iterations, preview)

    manifest = QtWidgets.QLineEdit()
    manifest.setObjectName("loopStitchManifestList")
    manifest.setMaxLength(4096)
    manifest.setPlaceholderText("Project-relative manifests, comma separated")
    inspect = button("Inspect selected manifests", "inspectLoopStitchManifests")
    run = button("Run Reviewed Tool Agents", "runLoopStitchManifests")
    run.setEnabled(False)
    row(manifest, inspect, run)
    hint = QtWidgets.QLabel("Inspect the exact command and hashes first; explicitly approve the run. "
                            "Each real manifest runs once. No automatic signoff.")
    hint.setWordWrap(True)
    layout.addWidget(hint)

    repair_rtl = QtWidgets.QLineEdit()
    repair_rtl.setObjectName("loopStitchRepairRtl")
    repair_rtl.setPlaceholderText("Existing project-relative RTL, e.g. rtl/top.sv")
    repair_category = QtWidgets.QComboBox()
    repair_category.setObjectName("loopStitchRepairCategory")
    repair_category.addItems(["assertion_failure", "mismatch", "formal_counterexample",
                              "elaboration_error", "tool_missing", "unknown"])
    proposal = button("Create Repair Proposal", "createLoopStitchRepairProposal")
    approve = button("Approve Candidate Copy", "approveLoopStitchRepairCandidate")
    approve.setEnabled(False)
    row(repair_rtl, repair_category, proposal, approve)
    repair_evidence = QtWidgets.QPlainTextEdit()
    repair_evidence.setObjectName("loopStitchRepairEvidence")
    repair_evidence.setPlaceholderText("Paste actual failure evidence. Proposal is read-only.")
    repair_evidence.setMaximumHeight(100)
    layout.addWidget(repair_evidence)
    results = QtWidgets.QPlainTextEdit()
    results.setObjectName("loopStitchResults")
    results.setReadOnly(True)
    results.setPlaceholderText("No Loop & Stitch execution or candidate approval yet.")
    results.setMinimumHeight(100)
    layout.addWidget(results)
    state = {"busy": False, "thread": None, "worker": None,
             "reviewed": None, "proposal": None}
    panel.loopState = state

    def show(payload):
        results.setPlainText(json.dumps(payload, indent=2, ensure_ascii=False, default=str))

    def selections():
        return tuple(dict.fromkeys(item.strip() for item in manifest.text().split(",")
                                   if item.strip()))

    def update_controls():
        busy = state["busy"]
        for widget in (iterations, preview, manifest, inspect, repair_rtl,
                       repair_category, repair_evidence, proposal):
            widget.setEnabled(not busy)
        run.setEnabled(not busy and state["reviewed"] is not None)
        approve.setEnabled(not busy and state["proposal"] is not None)

    def invalidate_review():
        state["reviewed"] = None
        update_controls()

    def invalidate_proposal():
        state["proposal"] = None
        update_controls()

    class PreviewAgent:
        def __init__(self, name, depends_on, callback):
            self.task = AgentTask(name, depends_on)
            self.callback = callback

        def execute(self, context):
            return AgentReport(self.task.agent_id, AgentStatus.PASS, self.callback(context),
                               findings=("planning preview only; no tools executed",))

    def run_preview():
        try:
            from .desktop import _agent
            # The existing graph-based plan is the only source of preview facts.
            # This is not an execution or verification verdict.
            snapshot = current_state()
            plan = _agent(snapshot, "inspect verification dependencies")
            agents = [
                PreviewAgent("graph-plan", (), lambda _: {"preview_plan": plan}),
                PreviewAgent("review", ("graph-plan",),
                             lambda context: {"preview_step_count":
                                 len(context["preview_plan"].get("steps", []))}),
            ]
            result = LoopStitchCoordinator().run(
                agents, policy=LoopPolicy(max_iterations=iterations.value()),
                required_outputs=("preview_plan", "preview_step_count"))
            payload = result.as_dict()
            payload["mode"] = "planning_preview_only_no_tool_execution"
            show(payload)
            alert("Loop & Stitch plan preview only; no tools ran")
        except Exception as exc:
            alert(f"Loop & Stitch preview failed: {exc}", True)

    def inspect_selected():
        try:
            reviewed = review_manifests(root, selections())
            state["reviewed"] = reviewed
            show({"mode": "review_required_before_execution", "manifests": reviewed})
            alert("Inspect commands and evidence, then approve the selected run")
        except Exception as exc:
            state["reviewed"] = None
            alert(f"Manifest review refused: {exc}", True)
        update_controls()

    class Worker(QtCore.QObject):
        succeeded = QtCore.pyqtSignal(object)
        failed = QtCore.pyqtSignal(str)

        def __init__(self, reviewed):
            super().__init__()
            self.reviewed = reviewed

        @QtCore.pyqtSlot()
        def execute(self):
            try:
                result = run_reviewed_manifests(root, tuple(self.reviewed), reviewed=self.reviewed)
                self.succeeded.emit(result.as_dict())
            except Exception as exc:
                self.failed.emit(f"{type(exc).__name__}: {exc}")

    def run_reviewed():
        if state["busy"] or not state["reviewed"]:
            return
        if tuple(state["reviewed"]) != selections():
            invalidate_review()
            alert("Selection changed; inspect manifests again", True)
            return
        accepted = QtWidgets.QMessageBox.question(
            panel, "Run reviewed tool agents",
            "Execute exactly the reviewed local manifest commands? " +
            ", ".join(selections()) + ". No automatic signoff.",
            defaultButton=QtWidgets.QMessageBox.StandardButton.No)
        if accepted != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        snapshot = copy.deepcopy(state["reviewed"])
        state["reviewed"] = None  # a new run always requires a fresh inspection
        state["busy"] = True
        thread = QtCore.QThread(panel)
        worker = Worker(snapshot)
        state.update(thread=thread, worker=worker)
        update_controls()
        results.setPlainText("RUNNING · reviewed local tools; still not signed off")
        worker.moveToThread(thread)
        outcome = []

        def done():
            state.update(busy=False, thread=None, worker=None)
            if outcome and outcome[0][0]:
                payload = outcome[0][1]
                show(payload)
                alert("Loop & Stitch completed: " + payload["status"] + " (not signoff)")
            else:
                message = outcome[0][1] if outcome else "worker ended without evidence"
                results.setPlainText(str(message))
                alert("Loop & Stitch refused or failed: " + str(message), True)
            update_controls()

        worker.succeeded.connect(lambda payload: outcome.append((True, payload)))
        worker.failed.connect(lambda message: outcome.append((False, message)))
        worker.succeeded.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.started.connect(worker.execute)
        thread.finished.connect(done)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def propose():
        try:
            evidence = repair_evidence.toPlainText()
            if len(evidence.encode("utf-8")) > 32_000:
                raise ValueError("repair evidence exceeds 32 KB")
            rel = repair_rtl.text().strip()
            report = RepairProposalAgent(root, rel,
                {"category": repair_category.currentText(), "file": rel, "log": evidence}).execute({})
            state["proposal"] = report.outputs.get("repair_proposal:" + rel)
            show({"mode": "proposal_only", **report.as_dict()})
            alert("Review the proposal diff; the original RTL has not been changed")
        except Exception as exc:
            state["proposal"] = None
            alert(f"Repair proposal refused: {exc}", True)
        update_controls()

    def write_candidate():
        payload = state["proposal"]
        if not payload:
            return
        accepted = QtWidgets.QMessageBox.question(
            panel, "Approve separate candidate copy",
            "Write a NEW, unverified candidate under results/approved_repairs for " +
            payload["rtl_file"] + "? Original RTL will not be edited.",
            defaultButton=QtWidgets.QMessageBox.StandardButton.No)
        if accepted != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        try:
            written = approve_candidate_copy(root, payload, approved=True,
                expected_source_sha256=payload["source_sha256"],
                expected_candidate_sha256=payload["candidate_sha256"])
            show(written)
            state["proposal"] = None
            alert("Separate candidate copy written; verification NOT_RUN")
        except Exception as exc:
            alert(f"Candidate write refused: {exc}", True)
        update_controls()

    manifest.textChanged.connect(invalidate_review)
    repair_rtl.textChanged.connect(invalidate_proposal)
    repair_category.currentTextChanged.connect(invalidate_proposal)
    repair_evidence.textChanged.connect(invalidate_proposal)
    preview.clicked.connect(run_preview)
    inspect.clicked.connect(inspect_selected)
    run.clicked.connect(run_reviewed)
    proposal.clicked.connect(propose)
    approve.clicked.connect(write_candidate)
    panel.viewer = results
    panel.previewButton = preview
    panel.iterations = iterations
    panel.manifestInput = manifest
    panel.inspectButton = inspect
    panel.runButton = run
    panel.repairRtl = repair_rtl
    panel.repairEvidence = repair_evidence
    panel.repairButton = proposal
    panel.approveButton = approve
    return panel
