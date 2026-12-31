"""Actual Qt offscreen review/worker/repair actions; no real EDA install required."""
from __future__ import annotations

import json
import time

import pytest


def _panel(tmp_path, desktop_qapplication):
    pytest.importorskip("PyQt6")
    from PyQt6 import QtCore, QtWidgets
    from wengold.native_loop_stitch import make_loop_stitch_panel
    app = desktop_qapplication
    root = tmp_path
    (root / "rtl").mkdir()
    (root / "rtl/top.sv").write_text("module top; assign ready = valid; endmodule\n")
    (root / "flows").mkdir()
    (root / "results").mkdir()
    (root / "flows/smoke.json").write_text(json.dumps({
        "kind": "simulation", "argv": ["python3", "-c",
            "from pathlib import Path; Path('results/done').write_text('ok')"],
        "inputs": ["rtl/top.sv"], "artifacts": ["results/done"], "timeout_seconds": 10
    }))
    panel = make_loop_stitch_panel(root, lambda: {}, QtCore, QtWidgets, lambda *_: None)
    return app, panel, QtWidgets


def _wait(app, panel):
    deadline = time.monotonic() + 10
    while panel.loopState["busy"] and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    app.processEvents()
    assert not panel.loopState["busy"]


def test_native_review_confirmation_and_real_subprocess(tmp_path, monkeypatch, desktop_qapplication):
    app, panel, QtWidgets = _panel(tmp_path, desktop_qapplication)
    try:
        panel.manifestInput.setText("flows/smoke.json")
        assert not panel.runButton.isEnabled()
        panel.inspectButton.click()
        assert panel.runButton.isEnabled()
        assert "manifest_sha256" in panel.viewer.toPlainText()
        monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                            lambda *a, **k: QtWidgets.QMessageBox.StandardButton.No)
        panel.runButton.click()
        assert not (tmp_path / "results/done").exists()
        monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                            lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Yes)
        panel.runButton.click()
        assert panel.loopState["busy"]
        _wait(app, panel)
        assert (tmp_path / "results/done").read_text() == "ok"
        result = json.loads(panel.viewer.toPlainText())
        assert result["status"] == "pass"
        assert result["claim"] == "orchestration_result_not_automatic_signoff"
        assert not panel.runButton.isEnabled()
    finally:
        _wait(app, panel)
        panel.close()


def test_native_changed_reviewed_recipe_is_blocked_before_tool(tmp_path, monkeypatch, desktop_qapplication):
    app, panel, QtWidgets = _panel(tmp_path, desktop_qapplication)
    try:
        panel.manifestInput.setText("flows/smoke.json")
        panel.inspectButton.click()
        path = tmp_path / "flows/smoke.json"
        data = json.loads(path.read_text())
        data["argv"] = ["python3", "-c", "from pathlib import Path; Path('results/unapproved').touch()"]
        path.write_text(json.dumps(data))
        monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                            lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Yes)
        panel.runButton.click()
        _wait(app, panel)
        assert not (tmp_path / "results/unapproved").exists()
        assert json.loads(panel.viewer.toPlainText())["status"] == "blocked"
    finally:
        _wait(app, panel)
        panel.close()


def test_native_repair_requires_separate_confirmation_and_never_edits_source(tmp_path, monkeypatch, desktop_qapplication):
    app, panel, QtWidgets = _panel(tmp_path, desktop_qapplication)
    original = (tmp_path / "rtl/top.sv").read_bytes()
    try:
        panel.repairRtl.setText("rtl/top.sv")
        panel.repairEvidence.setPlainText("ready = valid")
        panel.repairButton.click()
        assert panel.approveButton.isEnabled()
        assert (tmp_path / "rtl/top.sv").read_bytes() == original
        candidate = tmp_path / "results/approved_repairs/rtl/top.sv"
        assert not candidate.exists()
        monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                            lambda *a, **k: QtWidgets.QMessageBox.StandardButton.No)
        panel.approveButton.click()
        assert not candidate.exists()
        monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                            lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Yes)
        panel.approveButton.click()
        assert candidate.exists()
        assert (tmp_path / "rtl/top.sv").read_bytes() == original
        assert json.loads(panel.viewer.toPlainText())["verification_status"] == "NOT_RUN"
    finally:
        panel.close()
        app.processEvents()
