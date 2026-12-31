"""Standalone WENGOLD Quantum Designer launcher."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description="Launch WENGOLD Quantum Designer")
    parser.add_argument("circuit", nargs="?", help="optional .json or .qasm circuit")
    parser.add_argument("--screenshot", metavar="PNG", type=Path,
                        help="render once, save a PNG, and exit")
    parser.add_argument("--check-backends", action="store_true",
                        help="check optional local simulators without launching Qt")
    parser.add_argument("--require-backend", action="append", default=[],
                        choices=("qiskit", "cirq", "quest"),
                        help="fail the backend check unless this simulator passes (repeatable)")
    args = parser.parse_args(argv)
    if args.require_backend and not args.check_backends:
        parser.error("--require-backend requires --check-backends")
    if args.check_backends:
        if args.circuit or args.screenshot is not None:
            parser.error("--check-backends cannot be combined with GUI arguments")
        from quantum.service.backend_check import print_check
        return print_check(args.require_backend)
    try:
        from PyQt6 import QtWidgets
    except ImportError as exc:
        print(f"Quantum Designer needs PyQt6: {exc}. Install with: "
              "pip install 'wengold[native,quantum]'", file=sys.stderr)
        return 2
    from quantum.ui.circuit_editor import build_editor

    class DesignerWindow(QtWidgets.QMainWindow):
        def closeEvent(self, event):
            if self.centralWidget().has_running_jobs():
                QtWidgets.QMessageBox.warning(
                    self, "Quantum job running", "Cancel the local quantum job or wait until it finishes before closing.")
                event.ignore()
                return
            super().closeEvent(event)

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["wengold-quantum"])
    window = DesignerWindow()
    window.setWindowTitle("WENGOLD Quantum Designer")
    window.resize(1180, 760)
    editor = build_editor(QtWidgets)
    window.setCentralWidget(editor)
    if args.circuit:
        try:
            editor.open_circuit(args.circuit)
        except (OSError, ValueError) as exc:
            print(f"Cannot open circuit: {exc}", file=sys.stderr)
            return 2
    window.show()
    if args.screenshot is not None:
        app.processEvents()
        if not window.grab().save(str(args.screenshot), "PNG"):
            print(f"Cannot save screenshot: {args.screenshot}", file=sys.stderr)
            return 2
        window.close()
        return 0
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
