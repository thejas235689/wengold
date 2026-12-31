"""Qt controller for one isolated, cancellable local simulator process."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from PyQt6 import QtCore

from quantum.service.job_worker import MAX_REQUEST_BYTES, read_response


class ProcessJob(QtCore.QObject):
    """Own the process and emit exactly one terminal result, then finished.

    Cancel wins if requested before settlement, including if a complete child
    response exists but has not yet been accepted by the UI. Hard-kill is only
    used on our dedicated local child process: never on a simulator QThread.
    """
    result_ready = QtCore.pyqtSignal(object)
    failed = QtCore.pyqtSignal(str)
    cancelled = QtCore.pyqtSignal(str)
    finished = QtCore.pyqtSignal()

    def __init__(self, request: dict, *, command=None):
        super().__init__()
        self.request = request
        self._command = tuple(command or (sys.executable, "-m", "quantum.service.job_worker"))
        self._cancel_requested = False
        self._settled = False
        self._start_called = False
        self._temporary = None
        self._response = None
        self.process = QtCore.QProcess(self)
        self.process.setStandardOutputFile(QtCore.QProcess.nullDevice())
        self.process.setStandardErrorFile(QtCore.QProcess.nullDevice())
        self.process.started.connect(self._started)
        self.process.finished.connect(self._exited)
        self.process.errorOccurred.connect(self._error)

    def start(self):
        if self._settled or self._start_called:
            return
        self._start_called = True
        if self._cancel_requested:
            self._settle("cancelled", "Cancelled.")
            return
        try:
            self._temporary = TemporaryDirectory(prefix="wengold-quantum-job-")
            directory = Path(self._temporary.name)
            request_path = directory / "request.json"
            payload = json.dumps(self.request, allow_nan=False).encode("utf-8")
            if len(payload) > MAX_REQUEST_BYTES:
                raise ValueError("quantum request exceeds the 2 MiB transport limit")
            request_path.write_bytes(payload)
            self._response = directory / "response.json"
            self.process.start(self._command[0], [
                *self._command[1:], str(request_path), str(self._response)])
        except Exception as exc:
            self._settle("failed", f"Cannot start quantum process: {exc}")

    def can_cancel(self):
        return not self._settled and not self._cancel_requested

    def cancel(self):
        if self._settled:
            return
        self._cancel_requested = True
        if self.process.state() == QtCore.QProcess.ProcessState.Running:
            self.process.kill()
        # A Starting process is killed by _started; an already stopped process
        # settles on its pending finished/error signal without accepting a result.

    def wait(self, msecs=30000):
        """Non-UI cleanup helper for callers already disposing test widgets."""
        return self.process.waitForFinished(msecs)

    def _started(self):
        if self._cancel_requested:
            self.process.kill()

    def _error(self, error):
        if error == QtCore.QProcess.ProcessError.FailedToStart:
            if self._cancel_requested:
                self._settle("cancelled", "Cancelled.")
            else:
                self._settle("failed", f"Cannot start quantum process: {self.process.errorString()}")
        # Crashes also emit finished; settle there once the child is reaped.

    def _exited(self, code, status):
        if self._settled:
            return
        if self._cancel_requested:
            self._settle("cancelled", "Cancelled; local worker stopped.")
            return
        if status != QtCore.QProcess.ExitStatus.NormalExit:
            self._settle("failed", "Quantum worker crashed or was terminated unexpectedly.")
            return
        try:
            if self._response is None or not self._response.is_file():
                raise RuntimeError(f"quantum worker exited {code} without a complete response")
            result = read_response(self._response, self.request["kind"])
            if code != 0:
                raise RuntimeError(f"quantum worker exited {code}; result discarded")
        except Exception as exc:
            self._settle("failed", str(exc))
            return
        self._settle("result_ready", result)

    def _settle(self, outcome, value):
        if self._settled:
            return
        self._settled = True
        if self._temporary is not None:
            try:
                self._temporary.cleanup()
            except OSError as exc:
                if outcome == "cancelled":
                    value += f" Temporary file cleanup failed: {exc}"
                else:
                    outcome, value = "failed", f"Temporary file cleanup failed: {exc}"
            self._temporary = None
        getattr(self, outcome).emit(value)
        self.finished.emit()
