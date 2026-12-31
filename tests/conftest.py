import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))



import pytest


@pytest.fixture(scope="session")
def desktop_qapplication():
    """Keep Qt alive while function-scoped widgets and workers tear down."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6 import QtWidgets

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app
