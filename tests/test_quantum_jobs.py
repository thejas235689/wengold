"""Child-protocol, real process and actual editor cancellation regression."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from quantum.core.circuit_ir import Circuit, Operation
from quantum.service.job_worker import (QuantumJobError, execute_request, make_request,
                                        main, read_response)


def circuit(measured=False):
    operations = (Operation("h", "H", (0,)),)
    if measured:
        operations += (Operation("m", "MEASURE", (0,), classical_bits=(0,)),)
    return Circuit("job", 1, operations, num_clbits=int(measured))


def write_request(tmp_path, request):
    request_path, response_path = tmp_path / "request.json", tmp_path / "response.json"
    request_path.write_text(json.dumps(request))
    return request_path, response_path


def test_actual_child_replay_preserves_typed_immutable_snapshots(tmp_path):
    from quantum.service.trajectory import build_shot_trajectory
    request = make_request("replay", circuit(True), "does-not-exist", seed=24, shot=5)
    req, res = write_request(tmp_path, request)
    child = subprocess.run([sys.executable, "-m", "quantum.service.job_worker", str(req), str(res)],
                           capture_output=True, timeout=20)
    assert child.returncode == 0, child.stderr
    trace = read_response(res, "replay")
    assert trace == build_shot_trajectory(circuit(True), seed=24, shot=5)
    with pytest.raises(TypeError):
        trace.snapshots[0].probabilities["0"] = 0.0
    assert not res.with_suffix(".partial").exists()
    with pytest.raises(QuantumJobError, match="does not match"):
        read_response(res, "simulation")


def test_replay_dispatch_does_not_create_backend(monkeypatch):
    from quantum import backends
    monkeypatch.setattr(backends, "create_backend", lambda *_: pytest.fail("replay invoked provider"))
    trace = execute_request(make_request("replay", circuit(True), "absent", shot=2))
    assert trace.shot == 2


def test_failed_child_fails_without_partial_success(tmp_path):
    req, res = write_request(tmp_path, make_request("simulation", circuit(), "unknown"))
    assert main([str(req), str(res)]) == 1
    assert not res.with_suffix(".partial").exists()
    with pytest.raises(QuantumJobError, match="unknown backend"):
        read_response(res, "simulation")


def test_response_transport_budget_discards_partial_file(tmp_path, monkeypatch):
    from quantum.service import job_worker
    req, res = write_request(tmp_path, make_request("replay", circuit(True), "none", shot=2))
    # A valid trace exceeds this deliberately lowered budget; the error envelope fits.
    monkeypatch.setattr(job_worker, "MAX_RESPONSE_BYTES", 160)
    assert main([str(req), str(res)]) == 1
    assert not res.with_suffix(".partial").exists()
    with pytest.raises(QuantumJobError, match="transport limit"):
        read_response(res, "replay")


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PyQt6")
    from PyQt6 import QtWidgets
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def until(app, predicate, seconds=15):
    deadline = time.monotonic() + seconds
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    assert predicate(), "Qt event/process deadline expired"


def observe(job):
    events = []
    job.result_ready.connect(lambda value: events.append(("result", value)))
    job.failed.connect(lambda value: events.append(("failed", value)))
    job.cancelled.connect(lambda value: events.append(("cancelled", value)))
    job.finished.connect(lambda: events.append(("finished", None)))
    return events


def clean(job, app):
    if job.can_cancel():
        job.cancel()
    if job.process.state().value:
        job.wait(10000)
    app.processEvents()


def test_cancel_running_process_discards_complete_but_unaccepted_result(app, tmp_path):
    from quantum.ui.process_job import ProcessJob
    from PyQt6 import QtCore
    # Synthetic worker writes a valid response (race control), then blocks.
    # Without cancel gating, the process's ready result could be shown later.
    marker = tmp_path / "late"
    command = (sys.executable, "-c",
        "import json, pathlib, sys, time; request, response = map(pathlib.Path, sys.argv[-2:]);"
        "response.write_text(json.dumps({'version':1,'kind':'simulation','ok':True,'result':"
        "{'job_id':'late','backend':'fake','status':'COMPLETED'}}));"
        "time.sleep(30); pathlib.Path(sys.argv[1]).write_text('ran')", str(marker))
    job = ProcessJob(make_request("simulation", circuit(), "fake"), command=command)
    events = observe(job)
    try:
        job.start()
        response = job._response
        until(app, lambda: response.is_file())
        assert job.process.state() == QtCore.QProcess.ProcessState.Running
        pid = job.process.processId()
        started = time.monotonic()
        job.cancel()
        job.cancel()  # repeat is harmless
        until(app, lambda: events and events[-1][0] == "finished", seconds=5)
        assert time.monotonic() - started < 5
        assert [key for key, _ in events] == ["cancelled", "finished"]
        assert job.process.state() == QtCore.QProcess.ProcessState.NotRunning
        assert job.process.processId() == 0
        if sys.platform.startswith("linux"):
            assert not Path(f"/proc/{pid}").exists()
        assert not response.parent.exists() and not marker.exists()
    finally:
        clean(job, app)


def test_cancel_during_start_and_failed_to_start_settle_once(app):
    from quantum.ui.process_job import ProcessJob
    request = make_request("simulation", circuit(), "fake")
    for command, cancel, expected in [
        ((sys.executable, "-c", "import time; time.sleep(30)"), True, "cancelled"),
        (("definitely-no-wengold-executable",), False, "failed"),
    ]:
        job = ProcessJob(request, command=command)
        events = observe(job)
        try:
            job.start()
            path = job._response
            if cancel:
                job.cancel()
            until(app, lambda: events and events[-1][0] == "finished")
            assert [key for key, _ in events] == [expected, "finished"]
            assert not path.parent.exists()
        finally:
            clean(job, app)


@pytest.mark.parametrize("script", ["pass", "raise SystemExit(2)",
    "import pathlib,sys; pathlib.Path(sys.argv[-1]).write_text('{partial')"])
def test_missing_or_invalid_response_fails_and_reaps(app, script):
    from quantum.ui.process_job import ProcessJob
    job = ProcessJob(make_request("simulation", circuit(), "fake"),
                     command=(sys.executable, "-c", script))
    events = observe(job)
    try:
        job.start()
        path = job._response
        until(app, lambda: events and events[-1][0] == "finished")
        assert [key for key, _ in events] == ["failed", "finished"]
        assert not path.parent.exists()
    finally:
        clean(job, app)


def test_real_backend_debug_process_trace_can_complete_after_cancelled_job(app):
    pytest.importorskip("qiskit_aer")
    from quantum.ui.process_job import ProcessJob
    job = ProcessJob(make_request("debug", circuit(), "qiskit"))
    events = observe(job)
    try:
        job.start()
        job.cancel()
        until(app, lambda: events and events[-1][0] == "finished")
        assert [key for key, _ in events] == ["cancelled", "finished"]
    finally:
        clean(job, app)
    followup = ProcessJob(make_request("debug", circuit(), "qiskit"))
    recovered = observe(followup)
    try:
        followup.start()
        until(app, lambda: recovered and recovered[-1][0] == "finished")
        assert [key for key, _ in recovered] == ["result", "finished"], recovered
        trace = recovered[0][1]
        assert trace.num_steps == 1
        assert trace.snapshot(1).probabilities == pytest.approx({"0": 0.5, "1": 0.5})
    finally:
        clean(followup, app)


def test_editor_cancel_replay_cleans_controls_and_does_not_apply_trace(app):
    from PyQt6 import QtWidgets
    from quantum.ui.circuit_editor import build_editor
    widget = build_editor(QtWidgets)
    try:
        widget.canvas.set_circuit(circuit(True))
        widget.replay_button.click()
        assert widget.has_running_jobs() and widget.cancel_button.isEnabled()
        assert not widget.run_button.isEnabled() and not widget.backend_combo.isEnabled()
        widget.cancel_button.click()
        assert not widget.cancel_button.isEnabled()
        until(app, lambda: not widget.has_running_jobs())
        assert "Cancelled" in widget.status_label.text()
        assert widget.debug_trace is None and not widget.debug_slider.isEnabled()
        assert widget.run_button.isEnabled() and widget.backend_combo.isEnabled()
        widget.replay_button.click()
        until(app, lambda: not widget.has_running_jobs())
        assert "Ideal shot replay ready" in widget.status_label.text()
        assert widget.debug_trace.num_steps == 2
    finally:
        for job in widget._workers[:]:
            clean(job, app)
        widget.close()
        app.processEvents()


def test_editor_cancel_actual_simulation_and_fresh_run_shows_result(app):
    pytest.importorskip("qiskit_aer")
    pytest.importorskip("matplotlib")
    from PyQt6 import QtWidgets
    from quantum.ui.circuit_editor import build_editor
    widget = build_editor(QtWidgets)
    try:
        widget.canvas.set_circuit(circuit())
        widget.state_visualizer.set_statevector([[1.0, 0.0], [0.0, 0.0]])
        widget.run_simulation()
        assert widget.has_running_jobs() and widget.cancel_button.isEnabled()
        widget.cancel_button.click()
        until(app, lambda: not widget.has_running_jobs())
        assert widget.state_visualizer._amplitudes.rowCount() == 1
        assert "Cancelled" in widget.status_label.text()
        widget.run_simulation()
        until(app, lambda: not widget.has_running_jobs())
        assert "COMPLETED" in widget.status_label.text(), widget.status_label.text()
        assert widget.state_visualizer._amplitudes.rowCount() == 2
    finally:
        for job in widget._workers[:]:
            clean(job, app)
        widget.close()
        app.processEvents()


@pytest.mark.parametrize("name", ["qiskit", "cirq", "quest"])
def test_actual_backend_child_process_result(name, tmp_path):
    if name == "quest":
        from quantum.backends import create_backend
        from quantum.backends.base import BackendUnavailable
        try:
            create_backend(name)
        except BackendUnavailable:
            if name in os.getenv("WENGOLD_REQUIRED_QUANTUM_BACKENDS", "").split(","):
                pytest.fail("required QuEST native bridge is unavailable")
            pytest.skip("optional QuEST bridge not built")
    else:
        pytest.importorskip(name)
        if name == "qiskit":
            pytest.importorskip("qiskit_aer")
    req, res = write_request(tmp_path, make_request("simulation", circuit(), name))
    child = subprocess.run([sys.executable, "-m", "quantum.service.job_worker", str(req), str(res)],
                           capture_output=True, timeout=20)
    assert child.returncode == 0, child.stderr
    result = read_response(res, "simulation")
    assert result.backend == name and result.status == "COMPLETED"
    assert result.probabilities == pytest.approx({"0": 0.5, "1": 0.5})
    assert result.statevector is not None and not result.counts


def test_job_discard_result_for_nonzero_exit_or_crash(app):
    from quantum.ui.process_job import ProcessJob
    request = make_request("simulation", circuit(), "fake")
    write = ("import json,pathlib,sys; pathlib.Path(sys.argv[-1]).write_text(json.dumps("
             "{'version':1,'kind':'simulation','ok':True,'result':"
             "{'job_id':'bad','backend':'fake','status':'COMPLETED'}}));")
    scripts = [write + "raise SystemExit(3)"]
    if os.name == "posix":
        scripts.append("import os,signal; os.kill(os.getpid(), signal.SIGKILL)")
    for script in scripts:
        job = ProcessJob(request, command=(sys.executable, "-c", script))
        events = observe(job)
        try:
            job.start()
            path = job._response
            until(app, lambda: events and events[-1][0] == "finished")
            assert [key for key, _ in events] == ["failed", "finished"]
            assert not path.parent.exists()
        finally:
            clean(job, app)
