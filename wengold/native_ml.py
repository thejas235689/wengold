"""Native desktop controls for the three self-contained verification experiments."""
import json

from PyQt6 import QtCore as C, QtGui as G, QtWidgets as W

from .learn import beal_agent, fermat_agent, poincare_agent, verification_ml as ml


class VerificationML(W.QDialog):
    MODES = (
        ("poincare", "FIFO search", "Smooth 4D Poincaré  /  Find simultaneous reads and writes at full, then empty."),
        ("beal", "Overflow", "Beal  /  Predict unsigned overflow in Aˣ + Bʸ and Cᶻ. Compare against exact integers."),
        ("fermat", "Draft SVA", "Fermat  /  Select a sample or describe one FIFO flag requirement in English."),
    )

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("WENGOLD · Verification ML")
        self.setObjectName("verificationML")
        self.setAttribute(C.Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(890, 640)
        self.setStyleSheet("""
            QLabel {color:#35445b; font-size:13px}
            QLabel#heading {color:#14243b; font-size:21px; font-weight:700}
            QLabel#summary {color:#22443c; background:#eaf7f3; padding:11px; font-weight:bold}
            QTableWidget {background:white; border:1px solid #dae1eb; color:#213651;
                          gridline-color:#e2e8f1; alternate-background-color:#f6f8fb}
            QHeaderView::section {background:#f0f3f8; color:#324560; padding:7px; font-weight:bold}
            QTabBar::tab {border:0; padding:10px; background:#f2f4f8; color:#344259}
            QTabBar::tab:selected {background:#ffdf4e; color:#2c2812}
            QComboBox, QSpinBox {padding:5px; border:1px solid #ced7e4; color:#20334e}
            QPlainTextEdit {padding:12px; background:#192a3f; color:#edf5ff;
                            font-family:monospace; font-size:14px}
            QPushButton#secondary {background:white; border:1px solid #ced7e4; color:#35445b}
            QPushButton#secondary:disabled {color:#9da9b9}
        """)
        outer = W.QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(11)
        heading = W.QHBoxLayout()
        title = W.QLabel("Verification ML")
        title.setObjectName("heading")
        heading.addWidget(title)
        heading.addStretch()
        heading.addWidget(W.QLabel("Local experiments    /    Demo data only"))
        outer.addLayout(heading)
        self.tabs = W.QTabBar()
        for _, label, _ in self.MODES:
            self.tabs.addTab(label)
        outer.addWidget(self.tabs)
        self.hint = W.QLabel()
        self.hint.setWordWrap(True)
        outer.addWidget(self.hint)

        controls = W.QHBoxLayout()
        self.param = W.QLabel()
        self.size_choice = W.QComboBox()
        self.size_choice.setMinimumWidth(85)
        self.seed_label = W.QLabel("Seed")
        self.seed = W.QSpinBox()
        self.seed.setRange(0, 999999)
        self.requirement = W.QComboBox()
        self.requirement.setEditable(True)
        self.requirement.setInsertPolicy(W.QComboBox.InsertPolicy.NoInsert)
        self.requirement.lineEdit().setMaxLength(240)
        self.requirement.addItem(fermat_agent.DEFAULT)
        for _, _, phrases, _ in fermat_agent.INTENTS.values():
            self.requirement.addItem(phrases[0])
        self.requirement.setAccessibleName("FIFO requirement")
        self.execute = W.QPushButton("Run")
        self.execute.setDefault(True)
        controls.addWidget(self.param)
        controls.addWidget(self.size_choice)
        controls.addWidget(self.seed_label)
        controls.addWidget(self.seed)
        controls.addWidget(self.requirement, 1)
        controls.addStretch()
        controls.addWidget(self.execute)
        outer.addLayout(controls)

        self.summary = W.QLabel()
        self.summary.setWordWrap(True)
        self.summary.setObjectName("summary")
        outer.addWidget(self.summary)
        self.grid = W.QTableWidget()
        self.grid.setAlternatingRowColors(True)
        self.grid.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.verticalHeader().hide()
        self.grid.verticalHeader().setDefaultSectionSize(29)
        self.grid.setSelectionBehavior(W.QAbstractItemView.SelectionBehavior.SelectRows)
        self.code = W.QPlainTextEdit()
        self.code.setReadOnly(True)
        outer.addWidget(self.grid, 1)
        outer.addWidget(self.code, 1)
        self.scope = W.QLabel()
        self.scope.setWordWrap(True)
        outer.addWidget(self.scope)
        actions = W.QHBoxLayout()
        self.copy_json = W.QPushButton("Copy JSON")
        self.copy_sv = W.QPushButton("Copy SystemVerilog")
        for button in (self.copy_json, self.copy_sv):
            button.setObjectName("secondary")
            button.setAutoDefault(False)
            actions.addWidget(button)
        actions.addStretch()
        close = W.QPushButton("Close")
        close.setAutoDefault(False)
        actions.addWidget(close)
        outer.addLayout(actions)

        self.copy_json.clicked.connect(lambda: self.copy(False))
        self.copy_sv.clicked.connect(lambda: self.copy(True))
        close.clicked.connect(self.close)
        self.execute.clicked.connect(self.evaluate)
        self.tabs.currentChanged.connect(self.select)
        self.size_choice.currentIndexChanged.connect(self.invalidate)
        self.requirement.currentTextChanged.connect(self.invalidate)
        self.seed.valueChanged.connect(self.invalidate)
        self.select(0)

    def select(self, index):
        self.task, _, hint = self.MODES[index]
        self.hint.setText(hint)
        text = self.task == "fermat"
        for w in (self.param, self.size_choice, self.seed_label, self.seed, self.grid):
            w.setVisible(not text)
        self.requirement.setVisible(text)
        self.code.setVisible(text)
        fifo = self.task == "poincare"
        self.param.setText("FIFO depth" if fifo else "Word width")
        self.size_choice.setAccessibleName(self.param.text())
        self.size_choice.clear()
        self.size_choice.addItems([str(v) for v in (poincare_agent.DEPTHS if fifo else beal_agent.WIDTHS)])
        self.size_choice.setCurrentIndex(1 if fifo else 0)
        self.evaluate()

    def invalidate(self):
        self.report = None
        self.copy_sv.setEnabled(False)
        self.copy_json.setEnabled(False)
        self.copy_sv.setText("Copy SystemVerilog")
        self.copy_json.setText("Copy JSON")
        self.summary.setText("Run to refresh results.")
        self.scope.clear()
        self.grid.setRowCount(0)
        self.code.clear()

    def evaluate(self):
        self.invalidate()
        options = {"requirement": self.requirement.currentText()} if self.task == "fermat" else {
            "depth" if self.task == "poincare" else "width": int(self.size_choice.currentText())}
        try:
            r = ml.run(self.task, seed=self.seed.value(), **options)
        except ValueError as exc:
            self.summary.setText(str(exc))
            return
        self.report = r
        self.summary.setText(r["summary"])
        self.scope.setText(r["scope"])
        headers, rows = ml.table(r)
        if headers:
            self.grid.setColumnCount(len(headers))
            self.grid.setHorizontalHeaderLabels(headers)
            header = self.grid.horizontalHeader()
            header.setSectionResizeMode(W.QHeaderView.ResizeMode.Stretch)
            if self.task == "beal":
                header.setSectionResizeMode(0, W.QHeaderView.ResizeMode.ResizeToContents)
            self.grid.setRowCount(len(rows))
            for i, row in enumerate(rows):
                for j, value in enumerate(row):
                    item = W.QTableWidgetItem(value)
                    item.setTextAlignment(C.Qt.AlignmentFlag.AlignCenter)
                    if row[-1] in ("full", "empty", "False equality"):
                        item.setBackground(G.QColor("#fff1b6"))
                    self.grid.setItem(i, j, item)
            self.grid.scrollToTop()
        else:
            self.code.setPlainText(r["sva"] or "No SVA emitted. Try a sample requirement.")
        self.copy_json.setEnabled(True)
        self.copy_sv.setEnabled(bool(ml.systemverilog(r)) and r.get("success", True))

    def copy(self, sv):
        if self.report is not None:
            value = ml.systemverilog(self.report) if sv else json.dumps(self.report, indent=2, allow_nan=False)
            W.QApplication.clipboard().setText(value)
            (self.copy_sv if sv else self.copy_json).setText("Copied")


def add_ml_action(page, row):
    button = W.QPushButton("Verification ML")
    button.setObjectName("verificationMLButton")
    button.setToolTip("Try local FIFO stimulus, overflow prediction and SVA drafting")
    button.clicked.connect(lambda: VerificationML(page).open())
    row.addWidget(button)
