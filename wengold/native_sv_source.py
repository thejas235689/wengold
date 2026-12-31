"""Source navigation helpers for the Qt editor. All outline matches are lexical."""
from __future__ import annotations

import re

from PyQt6.QtCore import QRect, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QSyntaxHighlighter, QTextCharFormat, QTextCursor, QTextFormat
from PyQt6.QtWidgets import QPlainTextEdit, QTextEdit, QWidget

IDENT = r"[a-zA-Z_][a-zA-Z0-9_$]*"
TOKEN = re.compile(
    r'(?P<comment>//.*|/\*.*?(?:\*/|$))|(?P<string>"(?:\\.|[^"\\])*"?)'
    r"|(?P<macro>[\x60$]" + IDENT + r")"
    r"|(?P<number>(?:\d[\d_]*)?'[sS]?[bBoOhHdD][0-9a-fA-F_xXzZ?]+|'[01xXzZ]|\b\d[\d_]*)"
    r"|(?P<word>" + IDENT + r")"
)
KEYWORDS = set("""
always always_ff always_comb always_latch assign automatic begin bind break case
casex casez class clocking const constraint continue cover covergroup coverpoint
default disable do else end endcase endclass endclocking endfunction endgenerate
endgroup endinterface endmodule endpackage endprogram endproperty endsequence endtask
enum event export extends extern final for foreach forever fork function generate
genvar if iff import initial inout input inside interface join join_any join_none
local localparam modport module negedge new or output package packed parameter
posedge priority program property protected pure rand randc ref repeat return
sequence static struct task typedef union unique virtual wait while with
assert assume restrict expect intersect throughout until
""".split())
TYPES = set("logic bit byte shortint int integer longint real wire reg signed unsigned string time void var".split())
PALETTE = {"comment": "#6b827a", "string": "#137858", "macro": "#a84f1c",
           "number": "#bc4c19", "keyword": "#7734b4", "type": "#006b86",
           "constant": "#98610b", "name": "#194fb4"}


def units(text):
    """QTextCursor and highlight positions count UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


def tokens(line, inside=False):
    start = 0
    if inside:
        end = line.find("*/")
        start = len(line) if end == -1 else end + 2
        yield "comment", 0, start, end == -1
    for match in TOKEN.finditer(line, start):
        value = match.group()
        kind = match.lastgroup
        if kind == "word":
            if value in KEYWORDS:
                kind = "keyword"
            elif value in TYPES:
                kind = "type"
            elif value.isupper():
                kind = "constant"
            else:
                kind = "name"
        yield kind, match.start(), match.end(), value.startswith("/*") and not value.endswith("*/")


class SVHighlighter(QSyntaxHighlighter):
    def __init__(self, doc):
        super().__init__(doc)
        self.enabled = False
        self.styles = {}
        for kind, color in PALETTE.items():
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            if kind == "keyword":
                fmt.setFontWeight(QFont.Weight.DemiBold)
            self.styles[kind] = fmt

    def highlightBlock(self, line):
        if not self.enabled:
            return
        inside = self.previousBlockState() == 1
        # Maintain UTF-16 offsets without re-encoding a long prefix per token.
        prev = pos = 0
        for kind, a, b, inside in tokens(line, inside):
            pos += units(line[prev:a])
            length = units(line[a:b])
            if kind != "name" or re.search(r"\b(module|class|interface|package)\s+$", line[max(0, a-24):a]):
                self.setFormat(pos, length, self.styles[kind])
            pos += length
            prev = b
        self.setCurrentBlockState(int(inside))


DECL = re.compile(
    r"\b(module|package|class|interface|program|property|sequence|covergroup|task|function|"
    r"parameter|localparam|input|output|inout|logic|reg|wire|bit)\b\s*"
    r"(?:(?:automatic|static|virtual|signed|unsigned|int|integer|bit|logic|reg|wire|void|var|type|string)\b\s*|\[[^]]*\]\s*)*"
    r"(" + IDENT + r")"
)
CHECK = re.compile(r"(?:\b(" + IDENT + r")\s*:\s*)?\b(assert|assume|cover)\s*(?:property\s*)?\(")
GROUPS = {"module": "Design units", "interface": "Design units", "package": "Design units",
          "program": "Design units", "class": "Classes", "input": "Ports", "output": "Ports",
          "inout": "Ports", "parameter": "Parameters", "localparam": "Parameters",
          "property": "Assertions", "sequence": "Assertions", "covergroup": "Coverage",
          "task": "Methods", "function": "Methods"}


def outline(text):
    """Return common declarations with 1-based line numbers. Never expand macros."""
    inside = False
    for number, line in enumerate(text.splitlines(), 1):
        clean = list(line)
        for kind, a, b, inside in tokens(line, inside):
            if kind in ("comment", "string"):
                clean[a:b] = " " * (b - a)
        line = "".join(clean)
        for m in DECL.finditer(line):
            kind, name = m.groups()
            if name in KEYWORDS or name in TYPES:
                continue
            group = GROUPS.get(kind, "Signals")
            yield group, kind, name, number
            if group in ("Ports", "Signals"):
                tail = line[m.end():]
                while extra := re.match(r"\s*,\s*(" + IDENT + r")\b", tail):
                    if extra[1] in KEYWORDS | TYPES:
                        break
                    yield group, kind, extra[1], number
                    tail = tail[extra.end():]
        for m in CHECK.finditer(line):
            yield "Assertions", m[2], m[1] or m[2], number


class Gutter(QWidget):
    def __init__(self, edit):
        super().__init__(edit)
        self.edit = edit

    def paintEvent(self, _event):
        e = self.edit
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#f8f9fb"))
        p.setFont(e.font())
        block = e.firstVisibleBlock()
        active = e.textCursor().blockNumber()
        while block.isValid():
            rect = e.blockBoundingGeometry(block).translated(e.contentOffset()).toRect()
            if rect.top() > self.height():
                break
            idx = block.blockNumber()
            if idx == active:
                p.fillRect(0, rect.y(), self.width(), rect.height(), QColor("#fff2b3"))
                p.fillRect(0, rect.y(), 3, rect.height(), QColor("#eab10b"))
            if idx + 1 in e.markers:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#cf3e32"))
                p.drawEllipse(7, rect.center().y() - 3, 7, 7)
            p.setPen(QColor("#755400" if idx == active else "#8290a3"))
            p.drawText(0, rect.y(), self.width() - 11, rect.height(),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(idx + 1))
            block = block.next()
        p.end()


class SourceEditor(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.setObjectName("rtlEditor")
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setFont(code_font(15))
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self.document().setDocumentMargin(10)
        self.setPlaceholderText("Choose a source file in the explorer.")
        self.setReadOnly(True)
        self.highlighter = SVHighlighter(self.document())
        self.markers = set()
        self.gutter = Gutter(self)
        self.blockCountChanged.connect(self.place_gutter)
        self.updateRequest.connect(lambda *_: self.gutter.update())
        self.cursorPositionChanged.connect(self.current_line)
        self.place_gutter()
        self.current_line()

    def place_gutter(self):
        width = 32 + self.fontMetrics().horizontalAdvance("9") * max(2, len(str(self.blockCount())))
        self.setViewportMargins(width, 0, 0, 0)
        self.gutter.setGeometry(QRect(self.contentsRect().topLeft(), QSize(width, self.viewport().height())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_gutter()

    def current_line(self):
        line = QTextEdit.ExtraSelection()
        line.format.setBackground(QColor("#fff8d9"))
        line.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        line.cursor = self.textCursor()
        line.cursor.clearSelection()
        self.setExtraSelections([line] if not self.isReadOnly() else [])
        self.gutter.update()

    def jump(self, number, column=0):
        block = self.document().findBlockByNumber(number - 1)
        if block.isValid():
            cursor = QTextCursor(block)
            cursor.setPosition(block.position() + min(max(0, column), block.length() - 1))
            self.setTextCursor(cursor)
            self.setFocus()
            self.ensureCursorVisible()


def code_font(px):
    font = QFont("DejaVu Sans Mono")
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPixelSize(px)
    return font
