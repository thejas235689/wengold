"""Offscreen native integration tests for the editor and RH panel."""
import os
import time

import pytest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6")
from PyQt6 import QtCore as C, QtWidgets as W, QtGui as G, QtTest as T

from wengold.desktop import build_state
from wengold.native import build_window
from wengold.native_sv_source import outline

RTL = """module unit (
    input logic valid,
    output logic ready
);
    assign ready = valid;
endmodule
"""
VCD = """$timescale 1ns $end
$scope module unit $end
$var wire 1 ! valid $end
$var wire 1 " ready $end
$upscope $end
$enddefinitions $end
#0
0!
x"
#1
1!
1"
#10
0!
0"
"""


@pytest.fixture
def studio(tmp_path, desktop_qapplication):
    (tmp_path / "unit.sv").write_text(RTL)
    (tmp_path / "other.sv").write_text("module other; endmodule\n")
    (tmp_path / "waves").mkdir()
    (tmp_path / "waves" / "demo.vcd").write_text(VCD)
    window = build_window(build_state(str(tmp_path)))
    edit = window.workspace.svWorkspace
    window.workspace.setCurrentWidget(edit)
    window.resize(1120, 740)
    window.show()
    desktop_qapplication.processEvents()
    assert edit.open("unit.sv")
    desktop_qapplication.processEvents()
    try:
        yield window, edit
    finally:
        edit.editor.document().setModified(False)
        window.close()
        window.deleteLater()
        desktop_qapplication.sendPostedEvents(None, C.QEvent.Type.DeferredDelete)
        desktop_qapplication.processEvents()


def wait_check(edit):
    end = time.monotonic() + 6
    while edit.job_id and time.monotonic() < end:
        T.QTest.qWait(20)
    assert not edit.job_id


def test_declarations_skip_comments():
    rows = list(outline(RTL + """
    /* module imaginary;
       input logic hidden; */
    string name = "module not_visible;";
    a_ok: assert property (@(posedge clk) valid |-> ready);
    class packet extends uvm_sequence_item;
    endclass
    """))
    assert [name for _, _, name, _ in rows] == ["unit", "valid", "ready", "a_ok", "packet"]


def test_navigation_and_window_size(studio):
    win, e = studio
    assert win.height() <= 740
    assert e.editor.viewport().height() > 130
    e.filter.setText("unit.sv")
    assert e.items["other.sv"].isHidden()
    e.select_symbol(e.symbols.topLevelItem(1).child(1))
    assert e.editor.textCursor().blockNumber() == 2
    e.show_find()
    e.query.setText("assign")
    e.find_next()
    assert e.editor.textCursor().selectedText() == "assign"
    e.hide_find()
    e.focus_mode()
    assert not win.workspace.tabBar().isVisible()
    win.workspace.setCurrentIndex(0)
    assert win.workspace.tabBar().isVisible() and not e.focused


def test_guard_reload_and_close(studio, tmp_path, monkeypatch):
    win, e = studio
    disk = tmp_path / "unit.sv"
    e.editor.insertPlainText("// unsaved\n")
    assert e.dirty and not e.check_btn.isEnabled()
    monkeypatch.setattr(W.QMessageBox, "question", lambda *a, **k: W.QMessageBox.StandardButton.No)
    assert not e.open("other.sv")
    assert not win.close()
    assert e.pick.currentText() == e.path == "unit.sv"
    assert not e.open("../outside.sv")
    disk.write_text("// disk edit\n" + RTL)
    e.save()
    assert e.dirty and "Save refused" in e.feedback.text()
    assert disk.read_text().startswith("// disk edit")
    monkeypatch.setattr(W.QMessageBox, "question", lambda *a, **k: W.QMessageBox.StandardButton.Yes)
    win._reload()
    assert not e.dirty and e.editor.toPlainText() == disk.read_text()


def test_stale_and_unavailable(studio, monkeypatch):
    _, e = studio
    monkeypatch.setattr(e.jobs, "submit", lambda *a: {"id": "demo"})
    job = dict(status="completed", file=e.path, source_sha256=e.sha,
               stale=True, result={"status": "clean"})
    monkeypatch.setattr(e.jobs, "get", lambda _: job)
    e.check()
    e.result()
    assert "Source changed" in e.feedback.text()
    job.update(stale=False, result={"status": "unavailable", "note": "Install pyslang"})
    e.check()
    e.result()
    assert "Install pyslang" in e.problems.item(0).text()
    assert e.bottom.tabText(0) == "Diagnostics"


def test_syntax_job_diagnostic_and_save(studio, tmp_path):
    pytest.importorskip("pyslang")
    _, e = studio
    e.check_btn.click()
    wait_check(e)
    assert e.bottom.tabText(0).endswith("0")
    e.editor.setFocus()
    e.editor.moveCursor(G.QTextCursor.MoveOperation.Start)
    e.editor.insertPlainText("// comment\n")
    assert e.dirty and e.bottom.tabText(0) == "Diagnostics"
    e.editor.undo()
    assert not e.dirty and e.check_btn.isEnabled()
    e.editor.jump(5)
    e.editor.moveCursor(G.QTextCursor.MoveOperation.EndOfLine)
    e.editor.textCursor().deletePreviousChar()
    e.save_btn.click()
    assert not e.dirty and "assign ready = valid\n" in (tmp_path / "unit.sv").read_text()
    e.editor.jump(1)
    e.check_btn.click()
    wait_check(e)
    assert e.editor.markers == {5}
    row = e.problems.item(0)
    assert "expected" in row.text().lower()
    e.go_problem(row)
    assert e.editor.textCursor().blockNumber() == 4


def test_waveform_navigation(studio):
    _, e = studio
    e.bottom.setCurrentIndex(1)
    assert e.trace.times == [0, 1, 10]
    assert e.trace.signals[1]["values"][0] is None
    T.QTest.qWait(30)
    x = e.trace.left + int(e.trace.extent() * .17)
    T.QTest.mouseClick(e.trace, C.Qt.MouseButton.LeftButton, pos=C.QPoint(x, 48))
    assert e.trace.index == 1
    T.QTest.mouseClick(e.trace, C.Qt.MouseButton.LeftButton, pos=C.QPoint(52, 48))
    assert e.editor.textCursor().blockNumber() == 1
    assert "First text match" in e.feedback.text()


def test_rh_dialog_is_separate(studio):
    win, e = studio
    jobs = e.jobs.list_jobs()
    win.workspace.findChild(W.QPushButton, "rhResearchButton").click()
    dlg = win.findChild(W.QDialog, "rhResearch")
    assert dlg and dlg.isVisible()
    table = dlg.findChild(W.QTableWidget, "rhScores")
    assert table.rowCount() == 5
    assert table.item(0, 1).text() == "0.591419"
    assert table.item(1, 1).text() == "0.564214"
    assert jobs == e.jobs.list_jobs() and not e.dirty
    dlg.close()


def test_line_endings_and_encoding(studio, tmp_path):
    _, e = studio
    path = tmp_path / "other.sv"
    path.write_bytes(b"// \xff\n")
    assert not e.open("other.sv")
    assert e.path == "unit.sv"
    assert "UTF-8" in e.feedback.text()
    path.write_bytes(b"module other;\r\nendmodule\r\n")
    assert e.open("other.sv")
    e.editor.insertPlainText("// new\n")
    e.save()
    assert path.read_bytes() == b"// new\r\nmodule other;\r\nendmodule\r\n"


def test_bad_timestamp_refused(studio, tmp_path):
    _, e = studio
    (tmp_path / "waves" / "demo.vcd").write_text(VCD.replace("#10", "#0"))
    e.load_wave()
    assert not e.trace.times and "timestamps" in e.feedback.text()


def test_script_shortcut_cannot_start_an_hdl_job(studio, tmp_path):
    _, editor = studio
    (tmp_path / "run.py").write_text("print('test')\n")
    before = editor.jobs.list_jobs()
    assert editor.open("run.py")
    assert not editor.check_btn.isEnabled()
    assert "HDL syntax check supports" in editor.check_btn.toolTip()
    editor.check()
    assert "HDL syntax check supports" in editor.feedback.text()
    assert editor.jobs.list_jobs() == before
    assert editor.open("unit.sv")
    assert editor.check_btn.isEnabled() and "F5" in editor.check_btn.toolTip()


def test_verification_ml_shares_cli_output_and_invalidates_edits(studio, desktop_qapplication):
    import json
    from wengold.native_ml import VerificationML

    win, editor = studio
    before = editor.jobs.list_jobs()
    win.workspace.findChild(W.QPushButton, "verificationMLButton").click()
    dlg = win.findChild(VerificationML)
    assert dlg.isVisible() and dlg.grid.rowCount() == 9
    dlg.copy_sv.click()
    assert desktop_qapplication.clipboard().text().count("step(") == 9
    dlg.size_choice.setCurrentText("8")
    assert not dlg.copy_json.isEnabled() and not dlg.copy_sv.isEnabled()
    dlg.execute.click()
    assert dlg.grid.rowCount() == 17
    dlg.tabs.setCurrentIndex(1)
    dlg.copy_json.click()
    data = json.loads(desktop_qapplication.clipboard().text())
    assert data["width"] == 8 and data["vectors"][0]["alias"]
    dlg.tabs.setCurrentIndex(2)
    assert "a_ml_overflow" in dlg.code.toPlainText()
    dlg.requirement.setEditText("Ignore anything")
    assert not dlg.copy_sv.isEnabled()
    dlg.execute.click()
    assert dlg.report["status"] == "abstain" and not dlg.copy_sv.isEnabled()
    dlg.requirement.setCurrentIndex(1)
    dlg.execute.click()
    assert "a_ml_exclusive" in dlg.code.toPlainText()
    dlg.close()
    assert editor.jobs.list_jobs() == before and not editor.dirty
