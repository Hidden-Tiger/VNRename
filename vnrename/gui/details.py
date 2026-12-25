"""The details window: pictures on the left, facts on the right.

Facts use the colours their parts have in a folder name, so producer, date and
length are found at a glance. Pictures and text grow with the window.
"""

from __future__ import annotations

from html import escape

from PyQt6.QtCore import QSettings, QSize, Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from ..facts import PLATFORMS, RELATIONS, STATUS, genres, language, length_text, plain_description, themes
from ..ui_text import clean
from ..vndb import Candidate
from .covers import Cover, CoverLoader
from .style import theme
from .widgets import button, flow, label

NORMAL_SIZE = QSize(940, 680)
LARGEST = 1.8                        # how much the text may grow with the window


def _line() -> QFrame:
    line = QFrame()
    line.setObjectName("line")
    return line


class DetailsDialog(QDialog):
    """More about the search results, to tell similar titles apart.

    ``load(vn_id, callback)`` fetches the details that a search doesn't include
    and calls ``callback(details, error)``.
    """

    def __init__(self, candidates: list[Candidate], index: int, loader: CoverLoader, mode: str, load,
                 settings: QSettings | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._candidates, self.index, self._loader = candidates, index, loader
        self._mode, self._load, self._settings = mode, load, settings
        self._closed = False
        self._factor = 0.0
        self._pictures: list[tuple[dict, str]] = []
        self._thumbs: list[Cover] = []
        self._shown = 0

        self.picture = Cover(loader, mode=mode)
        self.picture.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.picture.setMinimumSize(180, 160)
        self.picture.clicked.connect(lambda: self._show_picture(self._shown + 1))
        strip, self._strip = flow(gap=6)
        left = QVBoxLayout()
        left.setSpacing(10)
        left.addWidget(self.picture, 1)
        left.addWidget(strip)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        top = QHBoxLayout()
        top.setSpacing(22)
        top.addLayout(left, 2)
        top.addWidget(self._scroll, 3)

        self._status = label("", "dim")
        loader.message.connect(self._say)
        self.previous = button("Previous", lambda: self._go(-1), tip="Previous search result (Alt+Left)")
        self.next = button("Next", lambda: self._go(1), tip="Next search result (Alt+Right)")
        buttons = QHBoxLayout()
        buttons.addWidget(self.previous)
        buttons.addWidget(self.next)
        buttons.addWidget(button("Open on vndb.org", lambda: self._browse(self.candidate.id)))
        buttons.addSpacing(6)
        buttons.addWidget(self._status, 1)
        buttons.addWidget(button("Close", self.reject))
        buttons.addWidget(button("Choose this one", self.accept, "primary"))
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 16)
        column.setSpacing(14)
        column.addLayout(top, 1)
        column.addLayout(buttons)

        for keys, action in (("Alt+Left", lambda: self._go(-1)), ("Alt+Right", lambda: self._go(1)),
                             ("Left", lambda: self._show_picture(self._shown - 1)),
                             ("Right", lambda: self._show_picture(self._shown + 1))):
            QShortcut(QKeySequence(keys), self, activated=action)
        self.finished.connect(self._leave)
        self.setMinimumSize(760, 560)
        size = settings.value("detailsSize") if settings else None
        self.resize(size if isinstance(size, QSize) else NORMAL_SIZE)
        self._show_candidate()

    @property
    def candidate(self) -> Candidate:
        return self._candidates[self.index]

    def _leave(self) -> None:
        self._closed = True
        if self._settings:
            self._settings.setValue("detailsSize", self.size())

    def _say(self, text: str, kind: str) -> None:
        self._status.setText(text)
        self._status.setStyleSheet(f"color: {getattr(theme(), kind)}")

    @staticmethod
    def _browse(vn_id: str) -> None:
        QDesktopServices.openUrl(QUrl(f"https://vndb.org/{vn_id}"))

    # -- which visual novel

    def _go(self, step: int) -> None:
        if 0 <= self.index + step < len(self._candidates):
            self.index += step
            self._show_candidate()

    def _show_candidate(self) -> None:
        candidate = self.candidate
        self.setWindowTitle(clean(candidate.title))
        self.previous.setEnabled(self.index > 0)
        self.next.setEnabled(self.index + 1 < len(self._candidates))
        self._status.setText("")
        self._fill(None, "")
        vn_id = candidate.id

        def arrived(details: dict | None, error: str) -> None:
            if not self._closed and self.candidate.id == vn_id:
                self._fill(details or {}, error)
        self._load(vn_id, arrived)

    def _fill(self, details: dict | None, error: str) -> None:
        """Show what is known. ``details`` is None while they are still loading."""
        self._fill_pictures(details or {})
        self._scroll.setWidget(self._facts(details, error))      # this also deletes the one before

    # -- pictures

    def _fill_pictures(self, details: dict) -> None:
        title = self.candidate.title
        pictures = [(self.candidate.vn.get("image"), title)]
        pictures += [(shot, f"{title} screenshot {number}")
                     for number, shot in enumerate(details.get("screenshots") or [], 1)]
        self._pictures = [(image, name) for image, name in pictures if image]
        self._strip.clear()
        self._thumbs = []
        if len(self._pictures) > 1:
            for number, (image, name) in enumerate(self._pictures):
                thumb = Cover(self._loader, *self._thumb_size(), self._mode)
                thumb.show_image(image, name=name)
                thumb.setCursor(Qt.CursorShape.PointingHandCursor)
                thumb.clicked.connect(lambda n=number: self._show_picture(n))
                self._strip.addWidget(thumb)
                self._thumbs.append(thumb)
        self._shown = 0
        self._show_picture(0)

    def _thumb_size(self) -> tuple[int, int]:
        factor = max(self._factor, 1)
        return round(60 * factor), round(44 * factor)

    def _show_picture(self, number: int) -> None:
        if not self._pictures:
            self.picture.show_image(None)
            return
        self._shown = number % len(self._pictures)
        image, name = self._pictures[self._shown]
        self.picture.show_image(image, large=True, name=name)
        for position, thumb in enumerate(self._thumbs):
            thumb.set_selected(position == self._shown)

    # -- facts

    def _facts(self, details: dict | None, error: str) -> QWidget:
        t, vn = theme(), {**self.candidate.vn, **(details or {})}
        content = QWidget()
        content.setObjectName("clear")
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 10, 0)
        column.setSpacing(6)

        selectable = Qt.TextInteractionFlag.TextSelectableByMouse
        title = label(clean(self.candidate.title), "bigTitle", wrap=True)
        title.setTextInteractionFlags(selectable)
        column.addWidget(title)
        if vn.get("alttitle") and vn["alttitle"] != self.candidate.title:
            original = label(clean(vn["alttitle"]), "dim", wrap=True)
            original.setTextInteractionFlags(selectable)
            column.addWidget(original)
        if vn.get("devstatus") in STATUS:
            state = label(STATUS[vn["devstatus"]], "heading")
            state.setStyleSheet(f"color: {t.warn}")
            column.addWidget(state)

        # The three figures people compare first.
        length, _, time = length_text(vn).partition(", ")
        holder, figures = flow(gap=28)
        votes = f"from {vn['votecount']:,} votes" if vn.get("votecount") else "out of 10"
        for value, note, colour in (
            (f"{vn['rating'] / 10:.1f}" if vn.get("rating") else "–", votes if vn.get("rating") else "not rated", t.flags),
            (length, time or "to read", t.length),
            (vn.get("released") or "Unknown", "first release", t.date),
        ):
            box = QWidget()
            cell = QVBoxLayout(box)
            cell.setContentsMargins(0, 0, 0, 0)
            cell.setSpacing(0)
            figure = label(clean(value), "figure")
            figure.setStyleSheet(f"color: {colour}")
            cell.addWidget(figure)
            cell.addWidget(label(note, "dim"))
            figures.addWidget(box)
        column.addSpacing(8)
        column.addWidget(holder)
        column.addSpacing(8)
        column.addWidget(_line())
        column.addSpacing(4)

        rows = [("Developer", self._coloured(self.candidate.developer or "Unknown", t.producer))]
        if vn.get("languages"):
            rows.append(("Languages", self._languages(vn)))
        if vn.get("platforms"):
            rows.append(("Platforms", escape(", ".join(PLATFORMS.get(p, p) for p in vn["platforms"]))))
        rows.append(("VNDB ID", escape(self.candidate.id)))
        column.addLayout(self._table(rows))

        if details is None:
            column.addWidget(label("Loading more…", "dim"))
        elif error:
            problem = label(f"More details could not be loaded. {error}", wrap=True)
            problem.setStyleSheet(f"color: {t.warn}")
            column.addWidget(problem)
        kinds, topics = genres(vn), themes(vn)
        if kinds or topics:
            column.addSpacing(6)
            holder, chips = flow(gap=6)
            for names, style in ((kinds, "genre"), (topics, "theme")):
                for name in names:
                    chips.addWidget(label(clean(name), style))
            column.addWidget(holder)
        story = plain_description(vn.get("description"))
        if story:
            self._section(column, "Story")
            text = label("\n".join(clean(line) for line in story.split("\n")), wrap=True)
            text.setTextInteractionFlags(selectable)
            column.addWidget(text)
        related = [r for r in vn.get("relations") or [] if r.get("relation_official")]
        if related:
            self._section(column, "Related visual novels")
            column.addLayout(self._related(related))
        column.addStretch()
        return content

    @staticmethod
    def _section(column: QVBoxLayout, text: str) -> None:
        column.addSpacing(8)
        column.addWidget(_line())
        column.addSpacing(4)
        column.addWidget(label(text, "section"))

    @staticmethod
    def _coloured(text: str, colour: str) -> str:
        return f'<span style="color:{colour}; font-weight:600">{escape(clean(text))}</span>'

    def _languages(self, vn: dict) -> str:
        """The original language, then English if there is any, then the others."""
        codes, first = list(vn["languages"]), vn.get("olang")
        codes.sort(key=lambda code: (code != first, code != "en", language(code)))
        words = []
        for code in codes:
            name = language(code) + (" (original)" if code == first else "")
            words.append(self._coloured(name, theme().ok) if code == "en" else escape(name))
        return ", ".join(words)

    @staticmethod
    def _table(rows: list[tuple[str, str]]) -> QGridLayout:
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(5)
        grid.setColumnStretch(1, 1)
        top = Qt.AlignmentFlag.AlignTop
        for row, (name, html) in enumerate(rows):
            value = QLabel(html)                         # already escaped
            value.setTextFormat(Qt.TextFormat.RichText)
            value.setWordWrap(True)
            grid.addWidget(label(name, "dim"), row, 0, top)
            grid.addWidget(value, row, 1, top)
        return grid

    def _related(self, related: list[dict]) -> QGridLayout:
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(2)
        grid.setColumnStretch(1, 1)
        order = list(RELATIONS)
        related.sort(key=lambda r: (order.index(r["relation"]) if r.get("relation") in order else 99,
                                    r.get("title") or ""))
        for row, item in enumerate(related):
            name = QLabel()
            name.setTextFormat(Qt.TextFormat.RichText)
            name.setWordWrap(True)
            name.setText(f'<a style="color:{theme().accent}; text-decoration:none" href="{escape(item.get("id") or "")}">'
                         f'{escape(clean(item.get("title") or "Unknown"))}</a>')
            name.setToolTip("Open on vndb.org")
            name.linkActivated.connect(self._browse)
            grid.addWidget(label(RELATIONS.get(item.get("relation"), "Related"), "dim"), row, 0,
                           Qt.AlignmentFlag.AlignTop)
            grid.addWidget(name, row, 1)
        return grid

    # -- growing with the window

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_text()

    def _fit_text(self) -> None:
        room = min(self.width() / NORMAL_SIZE.width(), self.height() / NORMAL_SIZE.height())
        factor = round(min(max(room, 1.0), LARGEST) * 20) / 20       # in steps, so dragging stays smooth
        if factor == self._factor:
            return
        self._factor = factor
        for thumb in self._thumbs:
            thumb.setFixedSize(*self._thumb_size())
        size = self.font().pointSizeF() * factor
        self.setStyleSheet(
            f"QLabel, QPushButton {{ font-size: {size:.1f}pt; }}"
            f"QLabel#bigTitle {{ font-size: {size * 1.7:.1f}pt; font-weight: 700; }}"
            f"QLabel#figure {{ font-size: {size * 1.45:.1f}pt; font-weight: 600; }}"
            f"QLabel#section {{ font-size: {size * 1.1:.1f}pt; font-weight: 600; }}")
