"""Local machine-learning research view, separate from verification evidence."""
from PyQt6 import QtCore as C, QtGui as G, QtWidgets as W

LABELS = {"ridge": "Ridge regression", "local_spacing": "Local spacing estimate",
          "recent_mean": "Four-gap mean",
          "train_mean": "Training mean", "last_gap": "Previous gap"}


class GapChart(W.QWidget):
    def __init__(self, predictions):
        super().__init__()
        self.setMinimumHeight(180)
        self.rows = predictions
        self.setAccessibleName("Observed and predicted gaps on held-out ordinates")

    def paintEvent(self, event):
        p = G.QPainter(self)
        p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), G.QColor("#f6f8fc"))
        low = min(0., min(min(row["actual"], row["ridge"]) for row in self.rows))
        high = max(max(row["actual"], row["ridge"]) for row in self.rows)
        x0, y0 = 65, 41
        width, height = self.width() - 98, self.height() - 74
        for tick in range(5):
            y = y0 + round(height * tick / 4)
            p.setPen(G.QColor("#dce2eb"))
            p.drawLine(x0, y, x0 + width, y)
            p.setPen(G.QColor("#52627a"))
            p.drawText(9, y + 5, f"{high-(high-low)*tick/4:.2f}")
        for idx, row in enumerate(self.rows):
            if idx % 4 == 0:
                p.drawText(x0 + round(width*idx/(len(self.rows)-1)) - 10, self.height()-10, str(row["index"]))
        for key, text, color, x in (("actual", "Observed gap", "#037a70", 65),
                                    ("ridge", "Ridge regression", "#784cbe", 240),
                                    ("local_spacing", "Local spacing estimate", "#ab6216", 443)):
            p.setPen(G.QPen(G.QColor(color), 2.2))
            p.drawLine(x, 19, x + 20, 19)
            p.drawText(x + 27, 24, text)
            points = [C.QPointF(x0 + width*i/(len(self.rows)-1),
                                y0 + height*(high-r[key])/(high-low))
                      for i, r in enumerate(self.rows)]
            p.drawPolyline(G.QPolygonF(points))
            p.setBrush(G.QColor(color))
            for point in points:
                p.drawEllipse(point, 2.8, 2.8)
        p.end()


def research_dialog(parent):
    from .learn.rh_agent import run
    report = run()
    dialog = W.QDialog(parent)
    dialog.setWindowTitle("WENGOLD · RH research")
    dialog.setObjectName("rhResearch")
    dialog.setAttribute(C.Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.resize(865, 660)
    dialog.setStyleSheet("""
        QDialog {background:white} QLabel {color:#28384a;font-size:13px}
        QLabel#title {font-weight:bold;font-size:20px}
        QTableWidget {border:1px solid #dce2eb;color:#27374b;gridline-color:#e8edf4}
        QHeaderView::section {background:#fff1b8;color:#30280a;font-weight:bold;border:0;padding:6px}
        QPushButton {background:#ffd449;border:1px solid #dcb43b;border-radius:5px;padding:7px 16px}
    """)
    box = W.QVBoxLayout(dialog)
    box.setContentsMargins(22, 18, 22, 18)
    box.setSpacing(11)
    title = W.QLabel("Riemann Hypothesis   /   Zeta-zero gap prediction")
    title.setObjectName("title")
    box.addWidget(title)
    box.addWidget(W.QLabel(f"RH status   {report['rh_status']}     ·     {report['n_zeros']} ordinates"
                           f"     ·     {report['train_size']} training examples"
                           f"     ·     {report['test_size']} held-out predictions"))
    box.addWidget(GapChart(report["predictions"]), 1)
    box.addWidget(W.QLabel("Horizontal axis shows the zero index. Lower prediction error is better."))
    table = W.QTableWidget(len(LABELS), 3)
    table.setObjectName("rhScores")
    table.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setHorizontalHeaderLabels(["Method", "Mean absolute error", "Root mean square error"])
    table.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeMode.Stretch)
    table.verticalHeader().hide()
    table.setFixedHeight(table.horizontalHeader().sizeHint().height() + len(LABELS) * table.verticalHeader().defaultSectionSize() + 18)
    for row, (key, label) in enumerate(LABELS.items()):
        scores = report["metrics"][key]
        for col, value in enumerate((label, f"{scores['mae']:.6f}", f"{scores['rmse']:.6f}")):
            item = W.QTableWidgetItem(value)
            if col:
                item.setTextAlignment(C.Qt.AlignmentFlag.AlignCenter)
            if key == report["best_baseline"]:
                item.setBackground(G.QColor("#e6f5ef"))
            table.setItem(row, col, item)
    table.setFocusPolicy(C.Qt.FocusPolicy.NoFocus)
    box.addWidget(table)
    for text in (report["summary"], report["scope"]):
        message = W.QLabel(text)
        message.setWordWrap(True)
        box.addWidget(message)
    row = W.QHBoxLayout()
    row.addWidget(W.QLabel(report["source"]))
    row.addStretch(1)
    copy = W.QPushButton("Copy JSON")
    def copy_report():
        import json
        W.QApplication.clipboard().setText(json.dumps(report, indent=2, allow_nan=False))
        copy.setText("Copied")
    copy.clicked.connect(copy_report)
    row.addWidget(copy)
    close = W.QPushButton("Close")
    close.clicked.connect(dialog.accept)
    row.addWidget(close)
    box.addLayout(row)
    return dialog


def add_rh_action(page, row):
    button = W.QPushButton("RH research")
    button.setObjectName("rhResearchButton")
    button.setToolTip("Run a local machine learning experiment on 128 zeta zeros")
    def launch():
        try:
            research_dialog(page).open()
        except Exception as exc:
            W.QMessageBox.warning(page, "RH research unavailable", str(exc))
    button.clicked.connect(launch)
    row.addWidget(button)
