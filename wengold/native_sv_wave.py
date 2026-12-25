"""Compact VCD view. Use the original timestamps, never a nominal clock."""
from collections import Counter
from math import log10

from PyQt6.QtCore import QRect, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from .native_sv_source import code_font

COLORS = ("#54dcc5", "#b499ff", "#6ab8ff", "#ef9c71", "#66db9a", "#f2cc65", "#c59cf8", "#68d2f0")


def value_label(value, width):
    if value is None:
        return "X"
    return str(value) if width == 1 else f"{value:0{min(16, (width + 3) // 4)}X}"


class Trace(QWidget):
    """Scroll vertically for all signals. Click the plot to snap to a sample."""
    signalPicked = pyqtSignal(str)
    left, head, row = 210, 33, 28

    def __init__(self):
        super().__init__()
        self.setObjectName("svTrace")
        self.setMouseTracking(True)
        self.load({}, [])

    def load(self, data, ports):
        self.times = data.get("times", [])
        self.scale = data.get("timescale") or "tick"
        self.index = len(self.times) // 2
        self.signals = list(data.get("signals", []))
        self.freq = Counter(s["name"].split(".")[-1] for s in self.signals)
        # Keep every alias that the WENGOLD importer returned. Bring one row per
        # matched port to the front and order those by the active declaration.
        first = {}
        for s in sorted(self.signals, key=lambda x: x["name"].count(".")):
            first.setdefault(s["name"].split(".")[-1], s)
        primary = [first[p] for p in dict.fromkeys(ports) if p in first]
        self.signals = primary + [s for s in self.signals if s not in primary]
        self.setMinimumHeight(self.head + self.row * len(self.signals))
        self.update()

    def extent(self):
        return max(1, self.width() - self.left - 19)

    def mousePressEvent(self, event):
        if not self.times:
            return
        x, y = event.position().x(), event.position().y()
        row = int((y - self.head) // self.row)
        if x < self.left:
            if 0 <= row < len(self.signals):
                self.signalPicked.emit(self.signals[row]["name"])
            return
        t = self.times[0] + (x - self.left) * (self.times[-1] - self.times[0]) / self.extent()
        self.index = min(range(len(self.times)), key=lambda i: abs(self.times[i] - t))
        self.update()

    def mouseMoveEvent(self, event):
        row = int((event.position().y() - self.head) // self.row)
        if 0 <= row < len(self.signals) and event.position().x() < self.left:
            self.setToolTip(self.signals[row]["name"] + "\nFind first matching token in the open source")
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setToolTip("Select the nearest recorded timestamp")
            self.setCursor(Qt.CursorShape.CrossCursor)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#151e2c"))
        p.setFont(code_font(12))
        p.setPen(QColor("#acbdd2"))
        if not self.times or not self.signals:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Load a VCD from the project to inspect signals.")
            p.end()
            return
        left, head, height = self.left, self.head, self.row
        start = self.times[0]
        span = max(1, self.times[-1] - start)

        def px(t):
            return left + round((t - start) * self.extent() / span)

        def fmt(t):
            return str(t) + (" " + self.scale[1:] if self.scale.startswith("1") and self.scale[1:].isalpha()
                             else " ticks")

        p.fillRect(0, 0, left, self.height(), QColor("#1c283a"))
        p.fillRect(0, 0, self.width(), head, QColor("#202c3e"))
        p.drawText(15, 21, "SIGNAL")
        p.drawText(left - 57, 21, "VALUE")
        unit = 10 ** max(0, int(log10(span / max(1, self.extent() // 86))))
        step = next(v * unit for v in (1, 2, 5, 10, 20) if v * unit >= span / max(1, self.extent() // 86))
        cur = px(self.times[self.index])
        tag = fmt(self.times[self.index])
        tag_w = p.fontMetrics().horizontalAdvance(tag) + 20
        tag_x = min(self.width() - tag_w - 3, max(left, cur - tag_w // 2))
        for t in range(((start + step - 1) // step) * step, self.times[-1] + 1, step):
            x = px(t)
            p.setPen(QColor("#344052"))
            p.drawLine(x, head, x, self.height())
            width = p.fontMetrics().horizontalAdvance(fmt(t))
            if x + width + 4 < self.width() and (x + width + 6 < tag_x or x > tag_x + tag_w):
                p.setPen(QColor("#acbdd2"))
                p.drawText(x + 3, 21, fmt(t))
        for row, signal in enumerate(self.signals):
            y = head + height * row
            if y > event.rect().bottom() or y + height < event.rect().top():
                continue
            p.setPen(QColor("#2d384a"))
            p.drawLine(0, y + height - 1, self.width(), y + height - 1)
            values, bits = signal["values"], signal["width"]
            name = signal["name"]
            leaf = name.rsplit(".", 1)[-1]
            label = name if self.freq[leaf] > 1 else leaf
            color = QColor(COLORS[row % len(COLORS)])
            p.setPen(color)
            p.drawText(15, y + 18, p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideLeft, left - 83))
            p.drawText(left - 57, y + 18, p.fontMetrics().elidedText(
                value_label(values[self.index], bits), Qt.TextElideMode.ElideLeft, 53))
            i, size = 0, min(len(self.times), len(values))
            previous = None
            while i < size:
                v = values[i]
                j = i + 1
                while j < size and values[j] == v:
                    j += 1
                a, b = px(self.times[i]), px(self.times[min(j, size - 1)])
                lo, hi, mid = y + height - 6, y + 6, y + height // 2
                p.setPen(QPen(QColor("#ff8383") if v is None else color, 1.6))
                if bits == 1 and v is not None:
                    level = hi if v else lo
                    if previous is not None:
                        p.drawLine(a, previous, a, level)
                    p.drawLine(a, level, b, level)
                    previous = level
                else:
                    previous = None
                    bevel = min(4, (b - a) // 2)
                    for level in (hi, lo):
                        p.drawLine(a, mid, a + bevel, level)
                        p.drawLine(a + bevel, level, b - bevel, level)
                        p.drawLine(b - bevel, level, b, mid)
                    label = value_label(v, bits)
                    if p.fontMetrics().horizontalAdvance(label) + 9 < b - a:
                        p.drawText(QRect(a, y, b - a, height), Qt.AlignmentFlag.AlignCenter, label)
                i = j
        gold = QColor("#ffda5c")
        p.setPen(gold)
        p.drawLine(cur, head - 5, cur, self.height())
        p.fillRect(tag_x, 4, tag_w, head - 9, gold)
        p.setPen(QColor("#1b2636"))
        p.drawText(QRect(tag_x, 4, tag_w, head - 9), Qt.AlignmentFlag.AlignCenter, tag)
        p.end()
