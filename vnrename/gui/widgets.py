"""Small building blocks used by the window and the dialogs."""

from __future__ import annotations

from html import escape

from PyQt6.QtCore import QPoint, QPointF, QRect, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QLayout, QListWidget, QListWidgetItem, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget,
)

from ..naming import NameLayout, NameParts
from ..vndb import Candidate
from .covers import Cover, CoverLoader
from .style import scaled, theme


def button(text: str, action, name: str = "", tip: str = "") -> QPushButton:
    result = QPushButton(text)
    result.setObjectName(name)
    result.setToolTip(tip)
    result.setAutoDefault(False)
    result.clicked.connect(lambda _checked=False: action())
    return result


def label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    """A label that shows text literally: folder names may look like HTML."""
    result = QLabel(text)
    result.setObjectName(name)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setWordWrap(wrap)
    return result


class FlowLayout(QLayout):
    """Puts widgets next to each other and starts a new line when one is full."""

    def __init__(self, parent: QWidget | None = None, gap: int = 5) -> None:
        super().__init__(parent)
        self.setContentsMargins(0, 0, 0, 0)
        self._gap, self._items = gap, []

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def clear(self) -> None:
        while self._items:
            widget = self.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.invalidate()

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, area: QRect) -> None:
        super().setGeometry(area)
        self._arrange(area, move=True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _arrange(self, area: QRect, move: bool) -> int:
        x = y = line = 0
        for item in self._items:
            if item.isEmpty():                           # hidden
                continue
            size = item.sizeHint()
            if x and x + size.width() > area.width():
                x, y, line = 0, y + line + self._gap, 0
            if move:
                item.setGeometry(QRect(area.topLeft() + QPoint(x, y), size))
            x, line = x + size.width() + self._gap, max(line, size.height())
        return y + line


def flow(gap: int = 5) -> tuple[QWidget, FlowLayout]:
    """A widget whose contents wrap."""
    holder = QWidget()
    layout = FlowLayout(holder, gap)
    policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
    policy.setHeightForWidth(True)
    holder.setSizePolicy(policy)
    return holder, layout


class ElidedLabel(QLabel):
    """One line of text that ends in "…" if there is not enough room."""

    def __init__(self, text: str = "", name: str = "", mode=Qt.TextElideMode.ElideRight) -> None:
        super().__init__(text)
        self.setObjectName(name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setToolTip(escape(text))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(self.text(), self._mode, self.width())
        painter.drawText(self.rect(), self.alignment() | Qt.AlignmentFlag.AlignVCenter, text)


class ChoiceBox(QComboBox):
    """A drop-down list. Styled ones lose their arrow, so it is drawn here."""

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = theme().text if self.isEnabled() else theme().dim
        painter.setPen(QPen(QColor(color), 1.6, cap=Qt.PenCapStyle.RoundCap, join=Qt.PenJoinStyle.RoundJoin))
        x, y = self.width() - 16, self.height() / 2
        painter.drawPolyline([QPointF(x - 4, y - 2), QPointF(x, y + 2), QPointF(x + 4, y - 2)])


class StepHeading(QWidget):
    """A numbered heading. The number is filled in while the step can be used."""

    def __init__(self, number: int, text: str) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self._number = label(str(number), "step")
        self.fit()
        self._number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self._number)
        row.addWidget(label(text, "heading"))
        row.addStretch()

    def fit(self) -> None:
        """Follow the text size. The style rounds the corners at 11 of 22 pixels."""
        self._number.setFixedSize(2 * scaled(11), 2 * scaled(11))

    def set_active(self, active: bool) -> None:
        self._number.setObjectName("step" if active else "stepIdle")
        self._number.style().unpolish(self._number)
        self._number.style().polish(self._number)


# ------------------------------------------------------------------- names

def colored_name(parts: NameParts, layout: NameLayout) -> str:
    """The new name as HTML, each part in its own color."""
    t = theme()
    colors = {"producer": t.producer, "date": t.date, "length": t.length, "title": t.text,
               "flags": t.flags, "tags": t.tags, "vndb": t.dim, "getchu": t.dim}
    html = ""
    for kind, text in parts.segments(layout):
        safe = escape(text).replace("]", "]&#8203;")     # allows a line break after a bracket
        weight = 600 if kind == "title" else 400
        html += f'<span style="color:{colors[kind]}; font-weight:{weight}">{safe}</span>'
    return html


# ----------------------------------------------------------- folder status

TODO, PLANNED, SKIPPED, FORMATTED = "todo", "planned", "skipped", "formatted"
STATUS_TEXT = {TODO: "Not looked at yet", PLANNED: "In the plan", SKIPPED: "Skipped",
               FORMATTED: "Already has the right name"}


def status_icon(status: str) -> QIcon:
    """Shapes differ as well as colors, so the status is readable without color."""
    t, size = theme(), 16
    picture = QPixmap(size * 3, size * 3)
    picture.setDevicePixelRatio(3)
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    def stroke(color: str, *points: tuple[float, float]) -> None:
        painter.setPen(QPen(QColor(color), 1.8, cap=Qt.PenCapStyle.RoundCap, join=Qt.PenJoinStyle.RoundJoin))
        painter.drawPolyline([QPointF(x, y) for x, y in points])

    check = ((4.6, 8.3), (7.0, 10.7), (11.4, 5.6))
    if status == PLANNED:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(t.accent))
        painter.drawEllipse(1, 1, 14, 14)
        stroke(t.on_accent, *check)
    elif status == FORMATTED:
        stroke(t.ok, *check)
    elif status == SKIPPED:
        stroke(t.dim, (4, 8), (12, 8))
    else:
        painter.setPen(QPen(QColor(t.dim), 1.4))
        painter.drawEllipse(2, 2, 12, 12)
    painter.end()
    icon = QIcon(picture)
    icon.addPixmap(picture, QIcon.Mode.Selected)         # otherwise Qt tints it on the chosen row
    return icon


# ----------------------------------------------------------------- results

def match_text(score: float) -> tuple[str, str]:
    t = theme()
    if score >= 0.85:
        return f"Strong match, {score:.0%}", t.ok
    if score >= 0.6:
        return f"Possible match, {score:.0%}", t.warn
    return f"Weak match, {score:.0%}", t.danger


COVER_SIZES = {"small": (44, 62), "medium": (62, 88), "large": (100, 142), "huge": (150, 213)}


class ResultTile(QWidget):
    """One search result."""

    details = pyqtSignal(object)

    def __init__(self, candidate: Candidate, loader: CoverLoader, cover_mode: str, cover_size: str) -> None:
        super().__init__()
        self.cover = Cover(loader, *COVER_SIZES[cover_size], cover_mode)
        self.cover.show_image(candidate.vn.get("image"), name=candidate.title)
        self._score = candidate.score
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addStretch()
        title = ElidedLabel(name="heading")
        title.setText(candidate.title)
        text.addWidget(title)
        original = candidate.vn.get("alttitle")
        if original and original != candidate.title:
            second = ElidedLabel(name="dim")
            second.setText(original)
            text.addWidget(second)
        facts = ElidedLabel(name="dim")
        facts.setText(f"{candidate.developer or 'Unknown developer'}, {candidate.vn.get('released') or 'no date'}")
        text.addWidget(facts)
        row = QHBoxLayout()
        self._match = ElidedLabel()
        self.refresh_colors()
        row.addWidget(self._match, 1)
        row.addWidget(button("Details", lambda: self.details.emit(candidate), "link"))
        text.addLayout(row)
        text.addStretch()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(12)
        layout.addWidget(self.cover)
        layout.addLayout(text, 1)

    def refresh_colors(self) -> None:
        words, color = match_text(self._score)
        self._match.setText(words)
        self._match.setStyleSheet(f"color: {color}")

    def sizeHint(self) -> QSize:
        lines = 5 * self.fontMetrics().height() + 10
        return QSize(200, max(self.cover.height(), lines) + 16)


# ----------------------------------------------------------------- notices

class Notice(QFrame):
    """A message inside the window, optionally with one action."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("notice")
        self._text = label(wrap=True)
        self._action = QPushButton()
        self._action.setObjectName("primary")
        self._action.setAutoDefault(False)
        self._callback = None
        self._action.clicked.connect(lambda: self._callback and self._callback())
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 8, 10, 8)
        row.addWidget(self._text, 1)
        row.addWidget(self._action)
        self.hide()

    def say(self, text: str, kind: str = "text", action: str = "", callback=None) -> None:
        """``kind`` is the name of a theme color: text, ok, warn or danger."""
        self._text.setText(text)
        self._text.setStyleSheet(f"color: {getattr(theme(), kind)}")
        self._action.setText(action)
        self._action.setVisible(bool(action))
        self._callback = callback
        self.setVisible(bool(text))

    def text(self) -> str:
        return self._text.text() if not self.isHidden() else ""


# ------------------------------------------------------------- name layout

PART_NAMES = {"producer": "Producer", "date": "Release date", "length": "Length",
              "title": "Title", "flags": "Flags", "tags": "Tags",
              "getchu": "Getchu number, such as [G36101], if the folder has one", "vndb": "VNDB ID, such as [VNDB-v4]"}


class LayoutEditor(QListWidget):
    """Order the parts by dragging, leave parts out by unchecking them."""

    changed = pyqtSignal()

    def __init__(self, layout: NameLayout) -> None:
        super().__init__()
        self.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.set_layout(layout)
        self.itemChanged.connect(lambda _: self.changed.emit())
        self.model().rowsMoved.connect(lambda *_: self.changed.emit())
        self.setFixedHeight(len(PART_NAMES) * scaled(30) + 10)

    def set_layout(self, layout: NameLayout) -> None:
        self.blockSignals(True)
        self.clear()
        for kind in (*layout.parts, *(k for k in PART_NAMES if k not in layout.parts)):
            item = QListWidgetItem(PART_NAMES[kind])
            item.setData(Qt.ItemDataRole.UserRole, kind)
            item.setSizeHint(QSize(100, scaled(28)))
            if kind == "title":                          # always needed, so it can't be unchecked
                item.setText("Title (always included)")
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
            else:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if kind in layout.parts else Qt.CheckState.Unchecked)
            self.addItem(item)
        self.blockSignals(False)

    def name_layout(self) -> NameLayout:
        kinds = []
        for row in range(self.count()):
            item = self.item(row)
            kind = item.data(Qt.ItemDataRole.UserRole)
            if kind == "title" or item.checkState() == Qt.CheckState.Checked:
                kinds.append(kind)
        return NameLayout(tuple(kinds))
