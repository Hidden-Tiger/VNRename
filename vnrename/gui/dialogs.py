"""Secondary windows: review, history, options and details."""

from __future__ import annotations

from dataclasses import dataclass, field

from PyQt6.QtCore import QSettings, Qt, QUrl
from PyQt6.QtGui import QColor, QDesktopServices
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QScrollArea,
    QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..naming import DEFAULT_LAYOUT, NameLayout, NameParts
from ..renamer import SHORTCUT_NAME, History, PlannedRename, RenameError, Session, add_shortcut
from ..ui_text import LENGTHS, clean, count
from ..vndb import Candidate
from .covers import BLUR, COVER, SHOW, Cover, CoverLoader
from .style import theme
from .widgets import ChoiceBox, LayoutEditor, button, coloured_name, label


# ----------------------------------------------------------------- options

@dataclass
class Options:
    """What the user can set. Remembered between runs."""

    cover_mode: str = BLUR
    original_titles: bool = False
    shortcuts: bool = False
    layout: NameLayout = field(default_factory=NameLayout)

    @classmethod
    def load(cls, settings: QSettings) -> "Options":
        mode = settings.value("coverMode", BLUR)
        parts = tuple(str(settings.value("nameLayout", "") or "").split(","))
        try:
            layout = NameLayout(parts)
        except ValueError:                               # nothing saved yet, or unreadable
            layout = DEFAULT_LAYOUT
        return cls(
            cover_mode=mode if mode in (BLUR, COVER, SHOW) else BLUR,
            original_titles=settings.value("originalTitles", False, bool),
            shortcuts=settings.value("shortcuts", False, bool),
            layout=layout,
        )

    def save(self, settings: QSettings) -> None:
        settings.setValue("coverMode", self.cover_mode)
        settings.setValue("originalTitles", self.original_titles)
        settings.setValue("shortcuts", self.shortcuts)
        settings.setValue("nameLayout", ",".join(self.layout.parts))


class OptionsDialog(QDialog):
    _EXAMPLE = NameParts("Key", "040428", 5, "Clannad", ("18+", "♫"), ("Drama",))
    _MODES = ((BLUR, "Blur them"), (COVER, "Hide them completely"), (SHOW, "Show them"))

    def __init__(self, options: Options, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Options")
        self.setMinimumWidth(460)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 16)
        column.setSpacing(8)

        column.addWidget(label("Folder name format", "heading"))
        column.addWidget(label("Drag to change the order. Untick what you don't want.", "dim"))
        self.editor = LayoutEditor(options.layout)
        self.editor.changed.connect(self._show_example)
        column.addWidget(self.editor)
        row = QHBoxLayout()
        self.example = QLabel()
        self.example.setTextFormat(Qt.TextFormat.RichText)
        row.addWidget(self.example, 1)
        row.addWidget(button("Reset", self._reset, "link"))
        column.addLayout(row)
        self.original = QCheckBox("Use original titles, for example Japanese, instead of romanised ones")
        self.original.setChecked(options.original_titles)
        column.addWidget(self.original)

        column.addSpacing(12)
        column.addWidget(label("Covers that VNDB flags as sexual or violent", "heading"))
        self.covers = ChoiceBox()
        for mode, text in self._MODES:
            self.covers.addItem(text, mode)
        self.covers.setCurrentIndex(self.covers.findData(options.cover_mode))
        column.addWidget(self.covers)

        column.addSpacing(12)
        column.addWidget(label("After renaming", "heading"))
        self.shortcuts = QCheckBox(f"Add a link to the VNDB page to each folder ({SHORTCUT_NAME})")
        self.shortcuts.setChecked(options.shortcuts)
        column.addWidget(self.shortcuts)
        column.addWidget(label("An existing file is never replaced. Undo leaves the link in the folder.",
                               "dim", wrap=True))

        column.addSpacing(12)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(button("Cancel", self.reject))
        save = button("Save options", self.accept, "primary")
        save.setDefault(True)
        buttons.addWidget(save)
        column.addLayout(buttons)
        self._show_example()

    def _reset(self) -> None:
        self.editor.set_layout(DEFAULT_LAYOUT)
        self._show_example()

    def _show_example(self) -> None:
        self.example.setText(coloured_name(self._EXAMPLE, self.editor.name_layout()))

    def options(self) -> Options:
        return Options(self.covers.currentData(), self.original.isChecked(),
                       self.shortcuts.isChecked(), self.editor.name_layout())


# ------------------------------------------------------------------ review

class ReviewDialog(QDialog):
    """The last step: the complete plan, one button to run it, and the outcome."""

    def __init__(self, plan: list[PlannedRename], vn_ids: dict[str, str], history: History,
                 shortcuts: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Review and rename")
        self.resize(980, 520)
        self._plan, self._vn_ids, self._history, self._shortcuts = plan, vn_ids, history, shortcuts
        self.renamed: list[PlannedRename] = []
        self.finished_run = False

        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 16)
        column.setSpacing(10)
        self.heading = label("", "heading")
        column.addWidget(self.heading)
        self.note = label("Nothing has been renamed yet. Untick a folder to leave it as it is.", "dim", wrap=True)
        column.addWidget(self.note)

        self.table = QTableWidget(len(plan), 3)
        self.table.setHorizontalHeaderLabels(["Old name", "New name", "Result"])
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for row, item in enumerate(plan):
            now = QTableWidgetItem(clean(item.old))
            now.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            now.setCheckState(Qt.CheckState.Checked)
            self.table.setItem(row, 0, now)
            after = QTableWidgetItem(clean(item.new))
            after.setForeground(QColor(theme().ok))
            self.table.setItem(row, 1, after)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.sectionResized.connect(self.table.resizeRowsToContents)
        self.table.setColumnHidden(2, True)
        self.table.itemChanged.connect(lambda _: self._update())
        column.addWidget(self.table)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel = button("Go back", self.reject)
        self.cancel.setDefault(True)                     # Enter must not rename by accident
        self.run_button = button("", self.run, "primary")
        buttons.addWidget(self.cancel)
        buttons.addWidget(self.run_button)
        column.addLayout(buttons)
        self._update()

    def chosen(self) -> list[int]:
        return [row for row in range(len(self._plan))
                if self.table.item(row, 0).checkState() == Qt.CheckState.Checked]

    def _update(self) -> None:
        if self.finished_run:
            return
        number = len(self.chosen())
        self.heading.setText(f"{count(number, 'folder')} will be renamed" if number else "No folder is ticked")
        self.run_button.setText(f"Rename {count(number, 'folder')}")
        self.run_button.setEnabled(number > 0)

    def run(self) -> None:
        rows = self.chosen()
        self.finished_run = True                         # also stops _update from changing the texts
        self.run_button.setEnabled(False)
        session, failed = self._history.new_session(), 0
        self.table.setColumnHidden(2, False)
        for row, item in enumerate(self._plan):
            text, colour = "Left as it is", theme().dim
            if row in rows:
                try:
                    self._history.rename(session, item)
                    self.renamed.append(item)
                    text, colour = "Renamed", theme().ok
                    if self._shortcuts and self._vn_ids.get(item.old):
                        add_shortcut(item.new_path, self._vn_ids[item.old])
                except (RenameError, OSError) as err:
                    if item in self.renamed:             # only the link is missing
                        text, colour = f"Renamed. {err}", theme().warn
                    else:
                        failed += 1
                        text, colour = f"Not renamed. {err}", theme().danger
            result = QTableWidgetItem(clean(text))
            result.setForeground(QColor(colour))
            self.table.setItem(row, 2, result)
            now = self.table.item(row, 0)
            now.setFlags(Qt.ItemFlag.ItemIsEnabled)
            now.setData(Qt.ItemDataRole.CheckStateRole, None)
        self.table.resizeRowsToContents()
        self.heading.setText(f"{count(len(self.renamed), 'folder')} renamed"
                             + (f", {failed} could not be renamed" if failed else ""))
        self.note.setText("You can bring the old names back at any time with History and undo.")
        self.run_button.hide()
        self.cancel.setText("Close")


# ----------------------------------------------------------------- history

class HistoryDialog(QDialog):
    """Past sessions, and undo for the newest one."""

    def __init__(self, history: History, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("History and undo")
        self.resize(860, 480)
        self._history = history
        self.changed = False
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 16)
        column.setSpacing(10)
        self.note = label(wrap=True)
        column.addWidget(self.note)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Current name", "Old name"])
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        column.addWidget(self.tree)
        buttons = QHBoxLayout()
        self.undo_button = button("", self.undo, "primary")
        buttons.addStretch()
        close = button("Close", self.accept)
        close.setDefault(True)
        buttons.addWidget(close)
        buttons.addWidget(self.undo_button)
        column.addLayout(buttons)
        self._fill()

    def _fill(self, message: str = "") -> None:
        self._sessions: list[Session] = self._history.sessions()
        self.tree.clear()
        for number, session in enumerate(self._sessions):
            when = session.time.replace("T", " ")
            top = QTreeWidgetItem([f"{when}, {count(len(session.items), 'folder')}", clean(session.items[0].base)])
            self.tree.addTopLevelItem(top)
            for item in session.items:
                top.addChild(QTreeWidgetItem([clean(item.new), clean(item.old)]))
            top.setExpanded(number == 0)
        if self._sessions:
            self.undo_button.setText(f"Undo newest: restore {count(len(self._sessions[0].items), 'name')}")
            message = message or "Undo works on the newest session first. Repeat it to go further back."
        self.undo_button.setVisible(bool(self._sessions))
        self.note.setText(message or "No renames yet. Once you rename folders, you can undo it here.")

    def undo(self) -> None:
        session, problems = self._sessions[0], []
        for item in session.items[::-1]:
            try:
                self._history.undo(session.id, item)
                self.changed = True
            except (RenameError, OSError) as err:
                problems.append(f"{clean(item.new)}: {err}")
        restored = len(session.items) - len(problems)
        message = f"{count(restored, 'old name')} restored."
        if problems:
            message += " Not restored:\n" + "\n".join(problems[:8])
        self._fill(message)


# ----------------------------------------------------------------- details

RELATIONS = {"char": "Shares characters", "fan": "Fandisc", "orig": "Original game", "preq": "Prequel",
             "seq": "Sequel", "ser": "Same series", "set": "Same setting", "side": "Side story",
             "par": "Parent story", "alt": "Alternative version"}


class DetailsDialog(QDialog):
    """More about one search result, to tell similar titles apart."""

    def __init__(self, candidate: Candidate, loader: CoverLoader, mode: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        vn = candidate.vn
        self.setWindowTitle(clean(candidate.title))
        self.resize(640, 480)
        cover = Cover(loader, 220, 310, mode)
        cover.show_image(vn.get("image"), large=True)

        facts = QVBoxLayout()
        facts.setSpacing(4)
        title = label(clean(candidate.title), "heading", wrap=True)
        font = title.font()
        font.setPointSizeF(font.pointSizeF() * 1.35)
        title.setFont(font)
        facts.addWidget(title)
        if vn.get("alttitle") and vn["alttitle"] != candidate.title:
            facts.addWidget(label(clean(vn["alttitle"]), "dim", wrap=True))
        facts.addSpacing(8)
        rating = f"{vn['rating'] / 10:.1f} out of 10" if vn.get("rating") else "Not rated"
        for name, value in (("Developer", candidate.developer or "Unknown"),
                            ("First release", vn.get("released") or "Unknown"),
                            ("Length", LENGTHS.get(vn.get("length"), "Unknown")), ("Rating", rating)):
            facts.addWidget(label(f"{name}: {clean(value)}", wrap=True))
        related = [r for r in vn.get("relations") or [] if r.get("relation_official")]
        if related:
            facts.addSpacing(10)
            facts.addWidget(label("Related visual novels", "heading"))
            for r in related:
                kind = RELATIONS.get(r.get("relation"), "Related")
                facts.addWidget(label(f"{kind}: {clean(r.get('title') or 'Unknown')}", wrap=True))
        facts.addStretch()
        content = QWidget()
        content.setObjectName("clear")
        content.setLayout(facts)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)

        top = QHBoxLayout()
        top.setSpacing(18)
        top.addWidget(cover, alignment=Qt.AlignmentFlag.AlignTop)
        top.addWidget(scroll, 1)
        buttons = QHBoxLayout()
        buttons.addWidget(button("Open on vndb.org", lambda: QDesktopServices.openUrl(
            QUrl(f"https://vndb.org/{candidate.id}"))))
        buttons.addStretch()
        buttons.addWidget(button("Close", self.reject))
        buttons.addWidget(button("Choose this one", self.accept, "primary"))
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 16)
        column.addLayout(top)
        column.addLayout(buttons)
