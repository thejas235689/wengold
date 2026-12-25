"""Native SystemVerilog workspace for WENGOLD. Imported by the Qt front end only."""
from __future__ import annotations

import re
from itertools import islice
from pathlib import Path

from PyQt6 import QtCore as C, QtGui as G, QtWidgets as W

from .native_sv_source import SourceEditor, outline, units
from .native_sv_wave import Trace
from .studio_workspace import Refused, list_evidence, save_source, source, waveform

ROLE = C.Qt.ItemDataRole.UserRole
SV = (".sv", ".svh", ".v", ".vh")
HDL_HINT = "HDL syntax check supports .sv, .svh, .v and .vh files only."
STYLE = """
QWidget#sv { background:#fff; }
#sv QWidget { color:#273344; font-size:13px; background:transparent; }
#sv QFrame { border:0; }
#sv QFrame#svTop { background:white; border-bottom:1px solid #dce1e9; }
#sv QFrame#svFiles, #sv QFrame#svOutline { background:#f8f9fc; }
#sv QFrame#svTrail { background:#fbfcfe; border-bottom:1px solid #e2e6ed; }
#sv QFrame#svFooter { background:#f7f9fc; border-top:1px solid #dde3eb; }
#sv QLabel#svWordmark { font-size:17px; color:#172031; font-weight:800; letter-spacing:1px; }
#sv QLabel#svTitle { font-size:15px; font-weight:600; }
#sv QLabel#svHeading { font-size:14px; font-weight:700; color:#1b2739; }
#sv QLabel#svSub { color:#687589; font-size:12px; }
#sv QLabel#svFeedback { color:#45556a; font-size:12px; }
#sv QLabel#svCount { color:#516178; font-size:11px; background:#e9edf4; border-radius:8px; padding:2px 7px; }
#sv QPushButton { background:white; color:#2a3547; border:1px solid #d2d9e3; padding:7px 12px; border-radius:6px; font-weight:600; }
#sv QPushButton:hover { background:#f2f5f9; border-color:#a5b3c7; }
#sv QPushButton:disabled { color:#838fa0; background:#f9fafc; border-color:#e2e7ef; }
#sv QPushButton#svCheck:enabled { background:#ffd34a; color:#211e13; border-color:#edbe35; }
#sv QPushButton#svCheck:hover { background:#ffdc6b; }
#sv QPushButton#svIcon { padding:5px; border:1px solid transparent; background:transparent; }
#sv QPushButton#svIcon:hover, #sv QPushButton#svIcon:checked { background:#e8edf6; }
#sv QPushButton:focus { border-color:#ab8822; }
#sv QLineEdit { background:white; border:1px solid #d7dfe9; border-radius:6px; padding:7px; }
#sv QLineEdit:focus { border:1px solid #dfb137; }
#sv QComboBox { background:transparent; border:none; padding:3px; font-weight:600; }
#sv QComboBox:hover { background:#edf1f7; }
#sv QComboBox QAbstractItemView { background:white; selection-background-color:#ffedaa; selection-color:#172235; }
#sv QTreeWidget, #sv QListWidget { border:0; outline:none; background:transparent; selection-color:#1b2a41; selection-background-color:#ffe99c; }
#sv QTreeWidget::item { border:0; height:28px; padding:0px 3px; }
#sv QTreeWidget::item:hover, #sv QListWidget::item:hover { background:#eaf0f8; }
#sv QTreeWidget::item:selected { background:#ffedac; color:#222b39; border-radius:4px; }
#sv QListWidget::item { padding:7px 12px; }
#sv QPlainTextEdit#rtlEditor { font-family:"DejaVu Sans Mono",monospace; font-size:15px; color:#233049;
    background:white; border:none; selection-background-color:#bbdcff; selection-color:#162134; }
#sv QSplitter::handle { background:#dce2ea; }
#sv QTabWidget::pane { border:none; }
#sv QTabBar::tab { border:none; border-bottom:3px solid transparent; padding:10px 15px 8px; background:#fff; color:#617085; font-weight:600; }
#sv QTabBar::tab:selected { color:#172235; border-bottom:3px solid #efbc28; }
#sv QTabBar::tab:hover { background:#f5f7fb; }
#sv QScrollBar:vertical { background:transparent; width:9px; }
#sv QScrollBar::handle:vertical { background:#b7c2d2; border-radius:3px; min-height:25px; }
#sv QScrollBar::add-line:vertical, #sv QScrollBar::sub-line:vertical { height:0; }
#sv QScrollBar::add-page:vertical, #sv QScrollBar::sub-page:vertical { background:transparent; }
#sv QScrollArea#svScope { background:#151e2c; }
"""

# Draw small, local line icons at the device's scale. No icon font is required.
ART = {
    "save": "3 3 15 3 21 9 21 21 3 21 3 3|7 3 7 10 16 10 16 5|7 20 7 14 17 14 17 20",
    "run": "6 4 20 12 6 20 6 4",
    "expand": "3 9 3 3 9 3|15 3 21 3 21 9|21 15 21 21 15 21|9 21 3 21 3 15",
    "restore": "3 9 9 9 9 3|15 3 15 9 21 9|21 15 15 15 15 21|9 21 9 15 3 15",
    "folder": "2 5 10 5 12 8 22 8 22 20 2 20 2 5",
    "search": "15 15 21 21", "close": "6 6 18 18|6 18 18 6",
    "wave": "1 15 6 15 6 6 12 6 12 18 18 18 18 10 23 10",
    "reload": "19 4 19 10 13 10", "good": "4 12 10 18 20 6",
    "alert": "12 3 22 21 2 21 12 3|12 9 12 14|12 17 12 17.3",
    "logo": "3 6 7 18 12 10 17 18 21 6",
    "left": "3 4 21 4 21 20 3 20 3 4|9 4 9 20",
    "right": "3 4 21 4 21 20 3 20 3 4|15 4 15 20",
}


def icon(name, color="#4c607a"):
    pix = G.QPixmap(48, 48)
    pix.fill(C.Qt.GlobalColor.transparent)
    pix.setDevicePixelRatio(2)
    p = G.QPainter(pix)
    p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
    if name in ART:
        if name == "logo":
            p.setPen(C.Qt.PenStyle.NoPen)
            p.setBrush(G.QColor("#ffd34a"))
            p.drawRoundedRect(0, 0, 24, 24, 5, 5)
            p.setBrush(C.Qt.BrushStyle.NoBrush)
        pen = G.QPen(G.QColor(color), 2.4 if name == "logo" else 1.8)
        pen.setJoinStyle(C.Qt.PenJoinStyle.RoundJoin)
        pen.setCapStyle(C.Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        if name == "search":
            p.drawEllipse(3, 3, 14, 14)
        if name == "reload":
            p.drawArc(3, 4, 17, 17, 23 * 16, 305 * 16)
        if name in ("folder", "run"):
            p.setBrush(G.QColor("#ffdc78" if name == "folder" else color))
        for points in ART[name].split("|"):
            coords = iter(map(float, points.split()))
            p.drawPolyline(G.QPolygonF([C.QPointF(a, b) for a, b in zip(coords, coords)]))
    else:
        tint = G.QColor(color)
        tint.setAlpha(26)
        p.setPen(C.Qt.PenStyle.NoPen)
        p.setBrush(tint)
        p.drawRoundedRect(0, 1, 24, 22, 4, 4)
        p.setPen(G.QColor(color))
        font = G.QFont("DejaVu Sans")
        font.setPixelSize(11 if len(name) > 1 else 15)
        font.setBold(True)
        p.setFont(font)
        p.drawText(C.QRect(0, 0, 24, 24), C.Qt.AlignmentFlag.AlignCenter, name)
    p.end()
    return G.QIcon(pix)


def layout(parent, horizontal=False, margins=(0, 0, 0, 0), gap=0):
    box = (W.QHBoxLayout if horizontal else W.QVBoxLayout)(parent)
    box.setContentsMargins(*margins)
    box.setSpacing(gap)
    return box


def frame(name, parent_layout, horizontal=False, margins=(0, 0, 0, 0), gap=0):
    panel = W.QFrame()
    panel.setObjectName(name)
    parent_layout.addWidget(panel)
    return layout(panel, horizontal, margins, gap)


def label(row, text, name="svSub", stretch=0):
    item = W.QLabel()
    item.setTextFormat(C.Qt.TextFormat.PlainText)
    item.setText(text)
    item.setObjectName(name)
    row.addWidget(item, stretch)
    return item


def action(row, image, title, tooltip, callback, name="svIcon"):
    btn = W.QPushButton(icon(image, "#251f13" if image == "run" else "#42536b"), title)
    btn.setObjectName(name)
    btn.setToolTip(tooltip)
    btn.setAccessibleName(tooltip)
    btn.setCursor(C.Qt.CursorShape.PointingHandCursor)
    btn.clicked.connect(lambda: callback())
    row.addWidget(btn)
    return btn


def picker(row, name, width):
    pick = W.QComboBox()
    pick.setObjectName(name)
    pick.setSizeAdjustPolicy(W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    pick.setMaximumWidth(width)
    pick.setMinimumContentsLength(6)
    row.addWidget(pick, 1)
    return pick


def tree(container, name):
    view = W.QTreeWidget()
    view.setObjectName(name)
    view.setHeaderHidden(True)
    view.setIndentation(15)
    view.setUniformRowHeights(True)
    view.setIconSize(C.QSize(20, 20))
    view.setTextElideMode(C.Qt.TextElideMode.ElideMiddle)
    view.setMinimumWidth(105)
    view.setExpandsOnDoubleClick(False)
    container.addWidget(view, 1)
    return view


def heading(column, text):
    row = frame("", column, True, (15, 12, 14, 10))
    label(row, text, "svHeading", 1)
    return label(row, "0", "svCount")


def group(view, title):
    item = W.QTreeWidgetItem(view, [title])
    font = item.font(0)
    font.setBold(True)
    item.setFont(0, font)
    item.setExpanded(True)
    return item


class SVWorkspace(W.QWidget):
    def __init__(self, root, files, jobs, alert, refresh_jobs):
        super().__init__()
        self.setObjectName("sv")
        self.setStyleSheet(STYLE)
        self.root, self.jobs = root, jobs
        self.alert, self.refresh_jobs = alert, refresh_jobs
        self.path = self.sha = self.job_id = None
        self.loading = False
        self.items = {}
        self.ports = []
        self.file_icons = {}
        self.focused = False
        box = layout(self)
        top = frame("svTop", box, True, (15, 11, 14, 11), 9)
        label(top, "").setPixmap(icon("logo", "#182233").pixmap(31, 31))
        label(top, "WENGOLD", "svWordmark")
        label(top, "   /   ")
        self.title = label(top, "SystemVerilog", "svTitle")
        top.addStretch(1)
        action(top, "search", " Find", "Find in file (Ctrl+F)", self.show_find, "svFindButton")
        self.save_btn = action(top, "save", " Save", "Save source (Ctrl+S)", self.save, "saveRtlButton")
        self.check_btn = action(top, "run", "Check HDL syntax", "Check saved Verilog or SystemVerilog (F5)",
                                self.check, "svCheck")
        self.fit = action(top, "expand", "", "Toggle editor focus mode (F11)", self.focus_mode)

        self.across = W.QSplitter()
        self.across.setHandleWidth(2)
        box.addWidget(self.across, 1)
        sidebar = W.QFrame()
        sidebar.setObjectName("svFiles")
        column = layout(sidebar)
        self.file_count = heading(column, "Explorer")
        row = frame("", column, True, (11, 1, 11, 9))
        self.filter = W.QLineEdit()
        self.filter.setObjectName("svFilter")
        self.filter.setPlaceholderText("Filter files")
        self.filter.setClearButtonEnabled(True)
        self.filter.addAction(icon("search"), W.QLineEdit.ActionPosition.LeadingPosition)
        self.filter.textChanged.connect(self.filter_files)
        row.addWidget(self.filter)
        self.files = tree(column, "svFilesTree")
        self.files.itemClicked.connect(self.select_file)
        self.files.itemActivated.connect(lambda item, _: self.select_file(item) if item.data(0, ROLE) != self.path else None)
        self.across.addWidget(sidebar)
        self.down = W.QSplitter(C.Qt.Orientation.Vertical)
        self.down.setHandleWidth(3)
        self.across.addWidget(self.down)
        self.upper = W.QSplitter()
        self.upper.setHandleWidth(2)
        self.down.addWidget(self.upper)
        center = W.QWidget()
        main = layout(center)
        row = frame("svTrail", main, True, (10, 5, 10, 5), 5)
        action(row, "left", "", "Toggle explorer", lambda: self.toggle(self.across, 0))
        self.file_badge = label(row, "")
        self.pick = picker(row, "rtlFilePicker", 380)
        self.pick.activated.connect(lambda _: self.open())
        action(row, "reload", "", "Open or reload selected source", self.open, "openRtlButton").setFixedSize(28, 28)
        row.addStretch(1)
        self.saved = label(row, "")
        action(row, "right", "", "Toggle outline", lambda: self.toggle(self.upper, 1))
        row = frame("svFindBar", main, True, (11, 3, 11, 3), 6)
        self.find_bar = row.parentWidget()
        self.query = W.QLineEdit()
        self.query.setPlaceholderText("Find in this file")
        self.query.returnPressed.connect(self.find_next)
        row.addWidget(self.query)
        action(row, "search", " Next", "Find next (Enter)", self.find_next, "svNext")
        action(row, "close", "", "Close search (Esc)", self.hide_find)
        self.find_bar.hide()
        self.editor = SourceEditor()
        main.addWidget(self.editor, 1)
        self.upper.addWidget(center)
        right = W.QFrame()
        right.setObjectName("svOutline")
        column = layout(right)
        self.symbol_count = heading(column, "Outline")
        self.symbols = tree(column, "svSymbols")
        self.symbols.setToolTip("Lexical outline of the current file. Select a declaration to jump to it.")
        self.symbols.setColumnCount(2)
        self.symbols.header().setStretchLastSection(False)
        self.symbols.header().setSectionResizeMode(0, W.QHeaderView.ResizeMode.Stretch)
        self.symbols.header().setSectionResizeMode(1, W.QHeaderView.ResizeMode.ResizeToContents)
        self.symbols.itemClicked.connect(self.select_symbol)
        self.symbols.itemActivated.connect(self.select_symbol)
        self.upper.addWidget(right)
        self.upper.setCollapsible(0, False)
        self.across.setCollapsible(1, False)
        self.down.setCollapsible(0, False)
        self.upper.setStretchFactor(0, 1)
        self.across.setStretchFactor(1, 1)
        self.down.setStretchFactor(0, 1)
        self.upper.setSizes([900, 252])
        self.across.setSizes([235, 1150])

        self.bottom = W.QTabWidget()
        self.bottom.setObjectName("svBottom")
        self.bottom.setDocumentMode(True)
        self.bottom.setMinimumHeight(72)
        self.problems = W.QListWidget()
        self.problems.setObjectName("svDiagnostics")
        self.problems.itemClicked.connect(self.go_problem)
        self.problems.itemActivated.connect(self.go_problem)
        self.bottom.addTab(self.problems, icon("alert"), "Diagnostics")
        scroll = W.QScrollArea()
        scroll.setObjectName("svScope")
        scroll.setWidgetResizable(True)
        self.trace = Trace()
        self.trace.signalPicked.connect(self.probe)
        scroll.setWidget(self.trace)
        self.bottom.addTab(scroll, icon("wave"), "Waveform")
        corner = W.QWidget()
        row = layout(corner, True, (3, 1, 9, 1), 5)
        self.vcd = picker(row, "svVcd", 250)
        self.vcd.setMinimumContentsLength(19)
        self.vcd.setToolTip("Project VCD traces. These files may predate your edits.")
        self.vcd.activated.connect(lambda _: self.load_wave())
        action(row, "reload", "", "Rescan traces and open selected VCD", self.load_wave, "svLoadVcd").setFixedSize(30, 28)
        self.bottom.setCornerWidget(corner)
        self.bottom.currentChanged.connect(self.switch_panel)
        self.down.addWidget(self.bottom)
        self.down.setSizes([545, 112])
        footer = frame("svFooter", box, True, (13, 6, 13, 6), 16)
        self.feedback = label(footer, "", "svFeedback", 1)
        self.feedback.setSizePolicy(W.QSizePolicy.Policy.Ignored, W.QSizePolicy.Policy.Preferred)
        self.position = label(footer, "")
        self.length = label(footer, "")
        label(footer, "UTF-8")
        self.editor.cursorPositionChanged.connect(self.cursor_changed)
        self.editor.document().contentsChange.connect(lambda *_: self.edited())
        self.editor.document().modificationChanged.connect(self.modified)
        self.timer = C.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.update_outline)
        self.poll = C.QTimer(self)
        self.poll.setInterval(140)
        self.poll.timeout.connect(self.result)
        for key, slot in (("Ctrl+S", self.save), ("Ctrl+F", self.show_find),
                          ("Ctrl+G", self.goto), ("F5", self.check),
                          ("F11", self.focus_mode), ("Escape", self.hide_find)):
            shortcut = G.QShortcut(G.QKeySequence(key), self)
            shortcut.setContext(C.Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
        self.refresh_files(files)
        self.refresh_waves()
        self.reset_check("Open a source file to check its syntax.")
        self.controls()

    @property
    def dirty(self):
        return bool(self.path and self.editor.document().isModified())

    @property
    def is_hdl(self):
        return bool(self.path and self.path.lower().endswith(SV))

    def tell(self, text, error=False):
        self.feedback.setText(text)
        self.feedback.setToolTip(text)
        self.feedback.setStyleSheet("color:#b43d2b" if error else "color:#45556a")
        self.alert(text, error)

    def toggle(self, splitter, index):
        sizes = splitter.sizes()
        sizes[index] = 0 if sizes[index] else 235
        splitter.setSizes(sizes)

    def focus_mode(self):
        win = self.window()
        if not hasattr(win, "workspace"):
            return
        if not self.focused:
            widgets = [win.menuBar(), win.projectNameLabel.parentWidget(), win.workspace.tabBar(),
                       win.workspace.statusLabel, win.statusBar(), win.ciwDock]
            self.restore = [w for w in widgets if not w.isHidden()]
            for widget in self.restore:
                widget.hide()
        else:
            for widget in self.restore:
                widget.show()
            self.restore = []
        self.focused = not self.focused
        self.fit.setIcon(icon("restore" if self.focused else "expand"))
        self.editor.setFocus()

    def show_find(self):
        self.find_bar.show()
        if self.editor.textCursor().hasSelection():
            self.query.setText(self.editor.textCursor().selectedText())
        self.query.setFocus()
        self.query.selectAll()

    def hide_find(self):
        self.find_bar.hide()
        self.editor.setFocus()

    def find_next(self):
        text = self.query.text()
        if not text:
            return
        if not self.editor.find(text):
            last = self.editor.textCursor()
            self.editor.moveCursor(G.QTextCursor.MoveOperation.Start)
            if not self.editor.find(text):
                self.editor.setTextCursor(last)
                self.tell("No match in this source.")

    def goto(self):
        n, ok = W.QInputDialog.getInt(self, "Go to line", "Line number", 1, 1, self.editor.blockCount())
        if ok:
            self.editor.jump(n)

    def cursor_changed(self):
        cursor = self.editor.textCursor()
        self.position.setText(f"Ln {cursor.blockNumber()+1}   Col {cursor.positionInBlock()+1}")
        self.length.setText(f"{self.editor.blockCount()} lines")

    def file_icon(self, name):
        ext = Path(name).suffix.lower()
        if ext not in self.file_icons:
            mark, tint = {".sv": ("SV", "#5941b2"), ".svh": ("H", "#7352b5"),
                          ".v": ("V", "#14699e"), ".f": ("F", "#ab6116"),
                          ".py": ("PY", "#21678d"), ".sh": ("$_", "#267260")}.get(
                              ext, (ext[1:3].upper() or "•", "#526880"))
            self.file_icons[ext] = icon(mark, tint)
        return self.file_icons[ext]

    def refresh_files(self, files):
        self.files.clear()
        self.items.clear()
        self.pick.clear()
        self.pick.addItems(files)
        self.pick.setCurrentText(self.path or "")
        self.file_count.setText(str(len(files)))
        project = group(self.files, Path(self.root).resolve().name)
        folders = {(): project}
        folder_icon = icon("folder", "#bf8c20")
        for rel in sorted(files, key=lambda p: ("/" not in p, p)):
            parts = Path(rel).parts
            parent = project
            for idx, part in enumerate(parts[:-1], 1):
                key = parts[:idx]
                if key not in folders:
                    folders[key] = group(parent, part)
                    folders[key].setIcon(0, folder_icon)
                parent = folders[key]
            item = W.QTreeWidgetItem(parent, [parts[-1]])
            item.setData(0, ROLE, rel)
            item.setIcon(0, self.file_icon(rel))
            item.setToolTip(0, rel)
            self.items[rel] = item
        self.filter_files(self.filter.text())
        if self.path in self.items:
            self.files.setCurrentItem(self.items[self.path])
        elif self.path and not self.dirty:
            self.path = self.sha = None
            self.editor.setReadOnly(True)
            self.editor.clear()
            self.update_outline()
            self.file_badge.clear()
            self.reset_check("The source was removed from the project.")
            self.controls()

    def filter_files(self, value):
        query = value.strip().casefold()
        def visible(item):
            rel = item.data(0, ROLE)
            show = not query or (rel and query in rel.casefold())
            for i in range(item.childCount()):
                show = visible(item.child(i)) or show
            item.setHidden(not show)
            if query and show:
                item.setExpanded(True)
            return show
        visible(self.files.invisibleRootItem())

    def select_file(self, item, column=0):
        name = item.data(0, ROLE)
        if name:
            if name != self.path:
                self.open(name)
        else:
            item.setExpanded(not item.isExpanded())

    def select_symbol(self, item, column=0):
        line = item.data(0, ROLE)
        if line:
            self.editor.jump(line)
        else:
            item.setExpanded(not item.isExpanded())

    def update_outline(self):
        self.symbols.clear()
        self.ports = []
        groups = {}
        count = 0
        if self.path and self.path.lower().endswith(SV):
            entries = outline(self.editor.toPlainText())
            for title, kind, name, line in islice(entries, 500):
                if title not in groups:
                    groups[title] = group(self.symbols, title)
                if title == "Ports":
                    self.ports.append(name)
                item = W.QTreeWidgetItem(groups[title], [name, str(line)])
                mark, tint = {"input": ("→", "#117968"), "output": ("←", "#005dba"),
                              "inout": ("↔", "#084ea1"), "module": ("M", "#5942b1"),
                              "parameter": ("P", "#a55b10"), "localparam": ("P", "#a55b10"),
                              "assert": ("A", "#975553")}.get(kind, (kind[:1].upper(), "#526884"))
                item.setIcon(0, icon(mark, tint))
                item.setData(0, ROLE, line)
                item.setToolTip(0, f"{kind} {name} · line {line}")
                item.setForeground(1, G.QColor("#738299"))
                item.setTextAlignment(1, C.Qt.AlignmentFlag.AlignRight | C.Qt.AlignmentFlag.AlignVCenter)
                count += 1
        if not count:
            W.QTreeWidgetItem(self.symbols, ["No SV declarations"])
        self.symbol_count.setText("500+" if count == 500 else str(count))
        self.cursor_changed()

    def controls(self):
        self.saved.setText(("Modified" if self.dirty else "Saved") if self.path else "")
        self.check_btn.setEnabled(self.is_hdl and not self.dirty and self.job_id is None)
        self.check_btn.setToolTip(self.check_btn.accessibleName() if self.is_hdl else HDL_HINT)
        self.cursor_changed()

    def modified(self, dirty):
        if self.loading or not self.path:
            return
        if dirty:
            hint = "Save before running syntax checks." if self.is_hdl else "Ctrl+S to save."
            self.tell(f"Unsaved changes to {self.path} · {hint}")
        else:
            self.tell(f"No unsaved changes in {self.path}.")
        self.controls()

    def edited(self):
        if self.loading or not self.path:
            return
        self.reset_check("Save before checking syntax." if self.dirty else "Check syntax to update diagnostics.")
        self.timer.start(190)
        self.controls()

    def open(self, rel=None):
        name = rel or self.pick.currentText()
        if not name:
            self.tell("Choose a source file.", True)
            return False
        opened = False
        try:
            data = source(self.root, name)
            # source() decodes invalid UTF-8 with replacement characters.
            # Never write that lossy representation back to the project.
            from hashlib import sha256
            if sha256(data["content"].encode()).hexdigest() != data["sha256"]:
                raise ValueError("This file must be converted to UTF-8 before editing.")
        except (OSError, Refused, ValueError, RuntimeError) as exc:
            self.tell(f"Cannot open {name} · {exc}", True)
        else:
            if not self.dirty or W.QMessageBox.question(
                self, "Unsaved RTL", "Discard unsaved source edits?",
                defaultButton=W.QMessageBox.StandardButton.No
            ) == W.QMessageBox.StandardButton.Yes:
                self.loading = True
                self.timer.stop()
                self.path, self.sha = name, data["sha256"]
                crlf = data["content"].count("\r\n")
                self.crlf = bool(crlf and crlf == data["content"].count("\n"))
                self.editor.highlighter.enabled = self.is_hdl
                self.title.setText("SystemVerilog" if name.lower().endswith((".sv", ".svh"))
                                   else "Verilog" if name.lower().endswith((".v", ".vh")) else "Source editor")
                self.editor.setReadOnly(False)
                self.editor.setPlainText(data["content"])
                self.editor.document().setModified(False)
                self.editor.current_line()
                self.file_badge.setPixmap(self.file_icon(name).pixmap(21, 21))
                self.loading = False
                self.reset_check("Check syntax to inspect this file.")
                self.update_outline()
                self.controls()
                opened = True
                hint = "Ctrl+G  Go to line     F5  Check syntax     F11  Focus mode" if self.is_hdl else HDL_HINT
                self.tell(f"Opened {name}  ·  {hint}")
        if self.path in self.items:
            self.files.setCurrentItem(self.items[self.path])
            self.pick.setCurrentText(self.path)
            self.pick.setToolTip(self.path)
        else:
            self.files.clearSelection()
        return opened

    def save(self):
        if not self.path or not self.dirty:
            self.tell("No changes to save." if self.path else "Open a source file before saving.")
            return
        try:
            content = self.editor.toPlainText()
            if self.crlf:
                content = content.replace("\n", "\r\n")
            result = save_source(self.root, self.path, content, self.sha)
        except (OSError, Refused, ValueError, RuntimeError) as exc:
            self.tell(f"Save refused · {exc}", True)
            return
        self.sha = result["sha256"]
        self.editor.document().setModified(False)
        self.reset_check("Saved. Recheck syntax and rerun affected verification.")
        self.tell(f"Saved {self.path} · Re-index and rerun affected checks." if self.is_hdl
                  else f"Saved {self.path}")
        self.controls()

    def reset_check(self, message):
        if self.path and not self.is_hdl:
            message = HDL_HINT
        self.poll.stop()
        self.job_id = None
        self.editor.markers.clear()
        self.editor.gutter.update()
        self.problems.clear()
        self.problems.addItem(message)
        self.bottom.setTabText(0, "Diagnostics")
        self.bottom.setTabIcon(0, icon("alert"))
        self.bottom.setTabToolTip(0, message)

    def check(self):
        if self.path and not self.is_hdl:
            self.tell(HDL_HINT)
            return
        if not self.check_btn.isEnabled():
            return
        try:
            job = self.jobs.submit("syntax", self.path)
            self.reset_check("Checking saved source…")
            self.job_id = job["id"]
            self.controls()
            self.tell(f"Checking {self.path} with pyslang…")
            self.poll.start()
        except Exception as exc:
            self.tell(f"Syntax job refused · {exc}", True)

    def result(self):
        if not self.job_id:
            return
        try:
            job = self.jobs.get(self.job_id)
        except Exception as exc:
            self.reset_check(str(exc))
            self.controls()
            self.tell(f"Could not read job · {exc}", True)
            return
        if job["status"] in ("queued", "running"):
            return
        self.poll.stop()
        self.job_id = None
        self.refresh_jobs()
        self.controls()
        if (job.get("stale") or self.dirty or job["file"] != self.path
                or self.sha != job.get("source_sha256")):
            msg = "Source changed. Reload the file and check again."
            self.reset_check(msg)
            self.tell(msg, True)
            return
        result = job.get("result") or {}
        rows = result.get("diagnostics", [])
        if job["status"] == "completed" and result.get("status") == "clean":
            msg = f"pyslang · No syntax diagnostics in {self.path}"
            self.reset_check(msg)
            self.bottom.setTabText(0, "Diagnostics  0")
            self.bottom.setTabIcon(0, icon("good", "#008661"))
            self.tell(msg)
            return
        if not rows:
            msg = result.get("note") or result.get("error") or f"Check {job['status']}"
            self.reset_check(msg)
            self.tell(msg, True)
        else:
            self.problems.clear()
            count = result.get("count", len(rows))
            self.bottom.setTabText(0, f"Diagnostics  {count}")
            self.bottom.setTabToolTip(0, f"Showing {len(rows)} of {count} diagnostics")
            for row in rows:
                line, column = row.get("line"), row.get("column") or 1
                prefix = f"Line {line}, column {column}" if line else "Other source"
                item = W.QListWidgetItem(icon("alert", "#c94b2e"), f"{prefix}    {row['message']}")
                if line:
                    self.editor.markers.add(line)
                    item.setData(ROLE, (line, column))
                self.problems.addItem(item)
            self.editor.gutter.update()
            self.tell(f"pyslang · Showing {len(rows)} of {count} diagnostics. Select a message to jump.", True)
        self.down.setSizes([500, 145])
        self.bottom.setCurrentIndex(0)

    def go_problem(self, item):
        location = item.data(ROLE)
        if location:
            line, column = location
            text = self.editor.document().findBlockByNumber(line - 1).text()
            self.editor.jump(line, units(text.encode()[:column-1].decode(errors="ignore")))

    def switch_panel(self, index):
        if index == 1 and not self.trace.times:
            self.load_wave()

    def refresh_waves(self):
        name = self.vcd.currentText()
        self.vcd.clear()
        self.vcd.addItems(list_evidence(self.root)["waveforms"])
        if name:
            self.vcd.setCurrentText(name)
        self.vcd.setPlaceholderText("No VCD")
        if name and name != self.vcd.currentText():
            self.trace.load({}, [])

    def load_wave(self):
        self.trace.load({}, [])
        try:
            self.refresh_waves()
            name = self.vcd.currentText()
            if not name:
                self.tell("No VCD in the project evidence folders.", True)
                return
            data = waveform(self.root, name)
            if not data["signals"] or not data.get("times"):
                raise ValueError("No VCD samples")
            stamps = data["times"]
            if (stamps[0] < 0 or stamps[-1] >= 2**64 or
                    any(a > b for a, b in zip(stamps, stamps[1:]))):
                raise ValueError("Expected nondecreasing unsigned 64-bit timestamps")
            self.update_outline()
            self.trace.load(data, self.ports)
            height = min(296, max(95, int(self.down.height() * .39)))
            self.down.setSizes([max(150, self.down.height() - height), height])
            self.bottom.setCurrentIndex(1)
            self.tell(f"{name}  ·  {len(data['times'])} timestamps  ·  {len(data['signals'])} signals  ·  "
                      f"{self.trace.scale} per tick  ·  Imported trace")
        except Exception as exc:
            self.tell(f"Cannot display VCD · {exc}", True)

    def probe(self, signal):
        leaf = signal.rsplit(".", 1)[-1]
        token = re.compile(r"(?<![\w$])" + re.escape(leaf) + r"(?![\w$])")
        for number, line in enumerate(self.editor.toPlainText().splitlines(), 1):
            match = token.search(line)
            if match:
                self.editor.jump(number, units(line[:match.start()]))
                self.tell(f"{signal}  ·  First text match in {self.path}, line {number}")
                return
        self.tell(f"No text match for {signal} in the open file.")
