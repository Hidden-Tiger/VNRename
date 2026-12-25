"""The main window: 1 folders, 2 visual novel, 3 new name, 4 review.

Work flows from left to right. Choosing a folder clears everything to its
right, so a name can never be left over from the folder before it.
"""

from __future__ import annotations

import os
from concurrent.futures import CancelledError, Future
from dataclasses import dataclass, field, replace

from PyQt6.QtCore import QEvent, QSettings, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QActionGroup, QDesktopServices, QGuiApplication, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea, QSplitter, QVBoxLayout, QWidget,
)

from ..facts import genres, release_text
from ..naming import (
    ADULT, ENGLISH, FANDISC, IMAGE, MACHINE, OST, UNCENSORED, UNKNOWN_DATE, NameParts, ParsedFolder, dropped_notes,
    is_date, parse_folder, split_list,
)
from ..renamer import (
    History, PlannedRename, folder_problem, folder_warning, list_folders, long_path_warning, plan_problem,
)
from ..ui_text import clean, count
from ..vndb import Candidate, SearchResult, VndbClient, VndbError, adult_hint, follow_release, score, suggest_parts
from .covers import Cover, CoverLoader, cover_url, is_withheld
from .details import DetailsDialog
from .dialogs import TEXT_SIZES, HistoryDialog, Options, OptionsDialog, ReviewDialog
from .style import apply_theme, scaled, set_look, theme
from .widgets import (
    COVER_SIZES, FORMATTED, PLANNED, SKIPPED, STATUS_TEXT, TODO, ChoiceBox, ElidedLabel, Notice,
    ResultTile, StepHeading, button, colored_name, flow, label, status_icon,
)

EXTRA_FIELDS = ("image.url,image.thumbnail,image.sexual,image.violence,rating")
MAX_RESULTS = 15
COVERS_AHEAD = 7                     # about as many as are visible at once
CONFIDENT, CLEAR_LEAD = 0.85, 0.05   # when the first result is picked automatically

MAX_GENRES = 6                       # suggested as tags

QUICK_FLAGS = ((ADULT, ADULT, "Adult content. Set automatically if VNDB rates the chosen release 18+."),
               (UNCENSORED, UNCENSORED, "Without mosaics"),
               (ENGLISH, ENGLISH, "Playable in English, officially or with a patch"),
               (MACHINE, MACHINE, "The translation is machine-made"),
               (IMAGE, IMAGE, "Disc images or an installer, not ready to play"),
               (OST, f"{OST} OST", "The soundtrack is included"),
               (FANDISC, f"{FANDISC} Fandisc", "The fandisc is included"))


@dataclass
class Folder:
    """One folder and what the user has decided about it."""

    parsed: ParsedFolder
    status: str = TODO
    planned: PlannedRename | None = None
    # Kept for planned folders, so that they can be opened again and changed.
    result: SearchResult | None = None
    candidate: Candidate | None = None
    releases: list[dict] = field(default_factory=list)
    release: dict | None = None
    parts: NameParts | None = None


class MainWindow(QMainWindow):
    _finished = pyqtSignal(object, object)   # callback, future: hops from the worker to the main thread

    def __init__(self, settings: QSettings | None = None, history: History | None = None) -> None:
        super().__init__()
        self.settings = settings or QSettings("HiddenTiger", "VNFolderRenamer")
        self.history = history or History()
        self.options = Options.load(self.settings)
        self.client = VndbClient(limit=MAX_RESULTS, extra_fields=EXTRA_FIELDS)
        self.covers = CoverLoader(self)
        self.covers.message.connect(self._say_briefly)
        self._brief = ""        # a message that goes away by itself
        self._brief_timer = QTimer(self, singleShot=True, interval=5000)
        self._brief_timer.timeout.connect(self._end_brief)
        self._finished.connect(self._deliver)

        self.base = ""
        self.folders: dict[str, Folder] = {}
        self.current: Folder | None = None
        self.result: SearchResult | None = None
        self.candidate: Candidate | None = None
        self.releases: list[dict] = []
        self.release: dict | None = None
        self.parts: NameParts | None = None
        self._ticket = 0        # raised whenever answers still on their way become outdated
        self._filling = False   # True while the program, not the user, changes the fields

        # Arrow keys can pass many folders quickly; only look up where they stop.
        self._search_timer = QTimer(self, singleShot=True, interval=180)
        self._search_timer.timeout.connect(self._find_current)

        self.setWindowTitle("VNRename")
        self.resize(1280, 800)
        self._build()
        self._apply_view()
        for key, restore in (("windowPlace", self.restoreGeometry), ("columnWidths", self.splitter.restoreState)):
            if self.settings.value(key) is not None:
                restore(self.settings.value(key))
        self._show_folder(None)
        self._update_plan_bar()

        last = str(self.settings.value("lastDirectory", "") or "")
        if last and not folder_problem(last):
            self.load_library(last)
        else:
            self._welcome()

    # ------------------------------------------------------------- building

    def _build(self) -> None:
        root = QWidget()
        column = QVBoxLayout(root)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self._build_top_bar())
        column.addSpacing(10)
        self.notice = Notice()
        holder = QVBoxLayout()
        holder.setContentsMargins(12, 0, 12, 0)
        holder.addWidget(self.notice)
        column.addLayout(holder)
        self.splitter = splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setContentsMargins(12, 0, 12, 12)
        splitter.setHandleWidth(10)
        splitter.setChildrenCollapsible(False)
        for panel, stretch in ((self._build_folders(), 3), (self._build_results(), 4), (self._build_name(), 4)):
            splitter.addWidget(panel)
            splitter.setStretchFactor(splitter.count() - 1, stretch)
        splitter.setSizes([330, 460, 460])
        column.addWidget(splitter, 1)
        column.addWidget(self._build_plan_bar())
        self.setCentralWidget(root)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=lambda: self.add_button.click())
        QShortcut(QKeySequence("F5"), self, activated=self.rescan)
        for keys, step in (("Ctrl++", 1), ("Ctrl+=", 1), ("Ctrl+-", -1)):
            QShortcut(QKeySequence(keys), self, activated=lambda s=step: self._step_view("text_size", TEXT_SIZES, s))
        QShortcut(QKeySequence("Ctrl+0"), self, activated=self._reset_sizes)

    @staticmethod
    def _panel(minimum: int) -> tuple[QWidget, QVBoxLayout]:
        panel = QWidget()
        panel.setObjectName("panel")
        panel.setMinimumWidth(minimum)
        column = QVBoxLayout(panel)
        column.setContentsMargins(14, 12, 14, 14)
        column.setSpacing(10)
        return panel, column

    def _build_top_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("topbar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 10, 12, 10)
        row.setSpacing(8)
        row.addWidget(label("Library", "dim"))
        self.path_label = ElidedLabel(name="heading", mode=Qt.TextElideMode.ElideMiddle)
        row.addWidget(self.path_label, 1)
        row.addWidget(button("Choose folder…", self.choose_library))
        self.rescan_button = button("Refresh", self.rescan, tip="Read the folder again (F5)")
        row.addWidget(self.rescan_button)
        row.addSpacing(12)
        row.addWidget(button("History and undo", self.show_history))
        self.view_button = QPushButton("View")
        self.view_button.setToolTip("Text size, cover size and colors")
        self.view_button.setMenu(self._build_view_menu())
        row.addWidget(self.view_button)
        row.addWidget(button("Options", self.show_options))
        return bar

    def _build_view_menu(self) -> QMenu:
        menu = QMenu(self)
        self.view_actions = {}
        for title, name, choices in (
            ("Text size", "text_size", [(n, "Normal" if n == 100 else f"{n}%") for n in TEXT_SIZES]),
            ("Cover size", "cover_size", [("small", "Small"), ("medium", "Normal"), ("large", "Large"),
                                          ("huge", "Very large")]),
            ("Colors", "colors", [("system", "Same as system"), ("light", "Light"), ("dark", "Dark")]),
        ):
            part, group = menu.addMenu(title), QActionGroup(self)
            for value, text in choices:
                action = part.addAction(text)
                action.setCheckable(True)
                group.addAction(action)
                action.triggered.connect(lambda _=False, n=name, v=value: self._set_view(n, v))
                self.view_actions[name, value] = action
        menu.addSeparator()
        for text, action in (("Larger text\tCtrl++", lambda: self._step_view("text_size", TEXT_SIZES, 1)),
                             ("Smaller text\tCtrl+-", lambda: self._step_view("text_size", TEXT_SIZES, -1)),
                             ("Normal sizes\tCtrl+0", self._reset_sizes)):
            menu.addAction(text, action)
        return menu

    def _build_folders(self) -> QWidget:
        panel, column = self._panel(230)
        column.addWidget(StepHeading(1, "Choose a folder"))
        self.filter_edit = QLineEdit(placeholderText="Filter folders", clearButtonEnabled=True)
        self.filter_edit.textChanged.connect(lambda _: self._apply_filter())
        column.addWidget(self.filter_edit)
        self.folder_list = QListWidget()
        self.folder_list.setObjectName("folders")
        self.folder_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.folder_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.folder_list.currentItemChanged.connect(lambda item, _: self._folder_clicked(item))
        self.folder_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.folder_list.customContextMenuRequested.connect(self._folder_menu)
        column.addWidget(self.folder_list, 1)
        self.show_formatted = QCheckBox()
        self.show_formatted.hide()                       # until a library is open
        self.show_formatted.toggled.connect(lambda _: self._apply_filter())
        column.addWidget(self.show_formatted)
        return panel

    def _build_results(self) -> QWidget:
        panel, column = self._panel(330)
        self.step2 = StepHeading(2, "Pick the visual novel")
        column.addWidget(self.step2)
        row = QHBoxLayout()
        self.search_edit = QLineEdit(placeholderText="Title, or a VNDB ID such as v4")
        self.search_edit.returnPressed.connect(self.search)
        self.search_button = button("Search", self.search)
        row.addWidget(self.search_edit, 1)
        row.addWidget(self.search_button)
        column.addLayout(row)
        self.search_status = label("", "dim", wrap=True)
        column.addWidget(self.search_status)
        self.retry_button = button("Try again", self._find_current)
        column.addWidget(self.retry_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.result_list = QListWidget()
        self.result_list.setObjectName("results")
        self.result_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.result_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.result_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.result_list.viewport().installEventFilter(self)     # Ctrl and the mouse wheel resize the covers
        self.result_list.currentRowChanged.connect(self._result_clicked)
        self.result_list.itemDoubleClicked.connect(
            lambda item: self.show_details(self.result.candidates[self.result_list.row(item)]))
        column.addWidget(self.result_list, 1)
        return panel

    def _build_name(self) -> QWidget:
        panel, column = self._panel(390)
        self.step3 = StepHeading(3, "Check the new name")
        column.addWidget(self.step3)

        card = QWidget()
        card.setObjectName("card")
        names = QVBoxLayout(card)
        names.setContentsMargins(12, 10, 12, 10)
        names.setSpacing(2)
        names.addWidget(label("Now", "dim"))
        self.old_name = label(wrap=True)
        names.addWidget(self.old_name)
        names.addSpacing(6)
        names.addWidget(label("New", "dim"))
        self.new_name = QLabel()
        self.new_name.setTextFormat(Qt.TextFormat.RichText)
        self.new_name.setWordWrap(True)
        names.addWidget(self.new_name)
        column.addWidget(card)

        content = QWidget()
        content.setObjectName("clear")
        inner = QVBoxLayout(content)
        inner.setContentsMargins(0, 0, 6, 0)
        inner.setSpacing(8)
        self.problem = label(wrap=True)
        self.warnings = label(wrap=True)
        inner.addWidget(self.problem)
        inner.addWidget(self.warnings)
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.title_edit, self.producer_edit, self.date_edit = QLineEdit(), QLineEdit(), QLineEdit()
        self.flags_edit = QLineEdit(placeholderText="Separate with commas")
        self.tags_edit = QLineEdit(toolTip="Tags go in parentheses, for example (Romance, Drama)")
        self.date_edit.setPlaceholderText("YYMMDD or Unknown")
        self.release_box = ChoiceBox()
        self.release_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.release_box.setMinimumContentsLength(12)
        self.release_box.setMaxVisibleItems(16)
        self.release_box.currentIndexChanged.connect(self._release_chosen)
        self.original_check = QCheckBox("Use the original title")
        self.original_check.toggled.connect(self._original_toggled)
        self.release_facts = label("", "dim", wrap=True)
        toggles, self.flag_row = flow()
        self.flag_buttons: dict[str, QPushButton] = {}
        self._fill_flag_buttons()
        self.genre_row_holder, self.genre_row = flow()
        self.genre_buttons: dict[str, QPushButton] = {}
        form.addRow("Title", self.title_edit)
        form.addRow("", self.original_check)
        release = QVBoxLayout()
        release.setSpacing(4)
        release.addWidget(self.release_box)
        release.addWidget(self.release_facts)
        form.addRow("Release", release)
        form.addRow("Producer", self.producer_edit)
        form.addRow("Date", self.date_edit)
        form.addRow("Flags", self.flags_edit)
        self.adult_hint = label("", "dim", wrap=True)
        flags = QVBoxLayout()
        flags.setSpacing(4)
        flags.addWidget(toggles)
        flags.addWidget(self.adult_hint)
        form.addRow(flags)
        form.addRow("Tags", self.tags_edit)
        form.addRow(self.genre_row_holder)
        for edit in (self.title_edit, self.producer_edit, self.date_edit, self.flags_edit, self.tags_edit):
            edit.textEdited.connect(lambda _: self._fields_edited())
        self._form_labels = [item.widget() for row in range(form.rowCount())
                             if (item := form.itemAt(row, QFormLayout.ItemRole.LabelRole)) and item.widget().text()]
        self.fields = content
        inner.addLayout(form)
        inner.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        column.addWidget(scroll, 1)

        row = QHBoxLayout()
        self.skip_button = button("&Skip", self.skip, tip="Leave this folder as it is and go to the next one")
        self.remove_button = button("Take out of plan", self.remove_from_plan)
        self.add_button = button("Add to plan", self.add_to_plan, "primary",
                                 "Nothing is renamed yet (Ctrl+Enter)")
        row.addWidget(self.skip_button)
        row.addWidget(self.remove_button)
        row.addWidget(self.add_button, 1)
        column.addLayout(row)
        return panel

    def _build_plan_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("bottombar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(26, 10, 26, 10)
        self.step4 = StepHeading(4, "Review and rename")
        row.addWidget(self.step4)
        row.addSpacing(16)
        self.plan_label = label("", "dim")
        row.addWidget(self.plan_label, 1)
        self.review_button = button("Review plan…", self.review, "primary")
        row.addWidget(self.review_button)
        return bar

    # ----------------------------------------------------- how things look

    def _say_briefly(self, text: str, kind: str) -> None:
        self._brief = text
        self.notice.say(text, kind)
        self._brief_timer.start()

    def _end_brief(self) -> None:
        if self.notice.text() == self._brief:            # and not something newer
            self.notice.say("")

    def _set_view(self, name: str, value) -> None:
        self.options = replace(self.options, **{name: value})
        self.options.save(self.settings)
        self._apply_view()

    def _step_view(self, name: str, choices, step: int) -> None:
        choices = list(choices)
        position = choices.index(getattr(self.options, name)) + step
        if 0 <= position < len(choices):
            self._set_view(name, choices[position])

    def _reset_sizes(self) -> None:
        self.options = replace(self.options, text_size=100)
        self._set_view("cover_size", "medium")

    def _apply_view(self) -> None:
        """Bring sizes and colors in line with the options."""
        app, schemes = QApplication.instance(), Qt.ColorScheme
        for name in ("text_size", "cover_size", "colors"):
            self.view_actions[name, getattr(self.options, name)].setChecked(True)
        set_look(self.options.text_size, self.options.colors)
        # Also tells the system, which draws the title bar and the file dialogs.
        app.styleHints().setColorScheme({"light": schemes.Light, "dark": schemes.Dark}.get(
            self.options.colors, schemes.Unknown))
        apply_theme(app)
        self.setMinimumSize(min(scaled(980), 1200), min(scaled(600), 700))
        for heading in self.findChildren(StepHeading):
            heading.fit()
        for text in self._form_labels:                   # line the labels up with the fields
            text.setFixedHeight(scaled(32))
        self.folder_list.setIconSize(QSize(scaled(16), scaled(16)))
        for row in range(self.result_list.count()):
            item = self.result_list.item(row)
            tile = self.result_list.itemWidget(item)
            tile.cover.setFixedSize(*COVER_SIZES[self.options.cover_size])
            item.setSizeHint(tile.sizeHint())
        self.refresh_colors()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if event.angleDelta().y():
                self._step_view("cover_size", COVER_SIZES, 1 if event.angleDelta().y() > 0 else -1)
            return True
        return super().eventFilter(watched, event)

    @staticmethod
    def _toggle(text: str, tip: str, action) -> QPushButton:
        toggle = QPushButton(text, checkable=True)
        toggle.setObjectName("toggle")
        toggle.setToolTip(tip)
        toggle.clicked.connect(lambda on: action(on))
        return toggle

    def _fill_flag_buttons(self) -> None:
        self.flag_row.clear()
        self.flag_buttons.clear()
        own = [(f, f, "Your own flag") for f in self.options.own_flags if f not in {q[0] for q in QUICK_FLAGS}]
        for flag, text, tip in (*QUICK_FLAGS, *own):
            toggle = self._toggle(clean(text).replace("&", "&&"), tip, lambda on, f=flag: self._flag_toggled(f, on))
            self.flag_buttons[flag] = toggle
            self.flag_row.addWidget(toggle)

    def _fill_genres(self, names: list[str]) -> None:
        """Offer the visual novel's genres as tags."""
        self.genre_row.clear()
        self.genre_buttons.clear()
        for name in names[:MAX_GENRES]:
            toggle = self._toggle(clean(name), "Genre on VNDB. Click to use it as a tag.",
                                  lambda on, n=name: self._genre_toggled(n, on))
            self.genre_buttons[name] = toggle
            self.genre_row.addWidget(toggle)
        self.genre_row_holder.setVisible(bool(names))
        self.tags_edit.setPlaceholderText("Pick below or type your own" if names else "Your own, separated by commas")

    # ----------------------------------------------------- background work

    def _when_done(self, future: Future, callback) -> None:
        """Call ``callback(result, error)`` on the main thread, unless outdated by then."""
        ticket = self._ticket

        def guarded(result, error) -> None:
            if ticket == self._ticket:
                callback(result, error)

        def hop(done: Future) -> None:
            try:
                self._finished.emit(guarded, done)
            except RuntimeError:
                pass                                     # the window is already gone
        future.add_done_callback(hop)

    @staticmethod
    def _deliver(callback, future: Future) -> None:
        try:
            result = future.result()
        except VndbError as err:
            callback(None, str(err))
        except CancelledError:
            pass
        else:
            callback(result, "")

    # -------------------------------------------------------------- library

    def _welcome(self) -> None:
        self.path_label.setText("None chosen yet")
        self.rescan_button.setEnabled(False)
        self.notice.say("Start by choosing the folder that contains your visual novel folders. "
                        "Nothing is renamed until you review the whole plan.",
                        action="Choose folder…", callback=self.choose_library)

    def choose_library(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose the folder that contains your visual novels", self.base)
        if path:
            self.open_library(path)

    def open_library(self, path: str) -> None:
        """Open a library the user picked, after checking that it makes sense."""
        path = os.path.abspath(path)
        problem = folder_problem(path)
        if problem:
            self.notice.say(problem, "danger", "Choose folder…", self.choose_library)
            return
        warning = folder_warning(path)
        if warning and not self._ask("Use this folder?", warning, "Use it anyway"):
            return
        if path != self.base and self.plan() and not self._ask(
                "Discard the plan?", f"{count(len(self.plan()), 'planned rename')} in the current library "
                "will be forgotten. Nothing has been renamed yet.", "Discard plan"):
            return
        self.load_library(path)

    def load_library(self, path: str) -> None:
        if path != self.base:
            self.folders.clear()
        self.base = path
        self.path_label.setText(clean(path))
        self.rescan_button.setEnabled(True)
        self.settings.setValue("lastDirectory", path)
        self.rescan()
        self.folder_list.setFocus()

    def rescan(self) -> None:
        """Read the library again, keeping decisions about folders that still exist."""
        if not self.base:
            return
        try:
            names = list_folders(self.base)
        except OSError as err:
            self.notice.say(f"The folder could not be read: {err.strerror}", "danger", "Try again", self.rescan)
            return
        known, selected = self.folders, self.current.parsed.name if self.current else ""
        self.folders = {}
        for name in names:
            parsed = parse_folder(name, self.options.layout)
            folder = known.get(name) or Folder(parsed)
            folder.parsed = parsed
            if folder.status in (TODO, FORMATTED):
                folder.status = FORMATTED if parsed.formatted else TODO
            self.folders[name] = folder
        self.notice.say("")
        if not names:
            self.notice.say("There are no folders in here.", "warn", "Choose folder…", self.choose_library)
        self._fill_folder_list(selected)
        self._update_plan_bar()

    def _fill_folder_list(self, select: str = "") -> None:
        self.folder_list.blockSignals(True)
        self.folder_list.clear()
        for name, folder in self.folders.items():
            item = QListWidgetItem(clean(name))
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.folder_list.addItem(item)
            self._show_status(item, folder)
        self.folder_list.blockSignals(False)
        self._apply_filter()
        item = self._item_of(select)
        if item is None or item.isHidden():
            item = self._next_item(None)
        self.folder_list.setCurrentItem(item)
        if item is None:
            self._show_folder(None)
            if self.folders and not self.filter_edit.text():
                self.notice.say("All folders already have the right name.", "ok")

    def _show_status(self, item: QListWidgetItem, folder: Folder) -> None:
        item.setIcon(status_icon(folder.status))
        text = STATUS_TEXT[folder.status]
        item.setToolTip(f"{item.text()}\n{text}")
        item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, text)

    def refresh_colors(self) -> None:
        """Redraw what does not follow a change of colors by itself."""
        for tile in self.result_list.findChildren(ResultTile):
            tile.refresh_colors()
        for row in range(self.folder_list.count()):
            item = self.folder_list.item(row)
            self._show_status(item, self.folders[item.data(Qt.ItemDataRole.UserRole)])
        self._update_preview()

    def _apply_filter(self) -> None:
        wanted = self.filter_edit.text().casefold()
        formatted = sum(f.status == FORMATTED for f in self.folders.values())
        self.show_formatted.setText(f"Show finished folders ({formatted})")
        self.show_formatted.setVisible(formatted > 0)
        for row in range(self.folder_list.count()):
            item = self.folder_list.item(row)
            folder = self.folders[item.data(Qt.ItemDataRole.UserRole)]
            hidden_format = folder.status == FORMATTED and not self.show_formatted.isChecked()
            item.setHidden(hidden_format or wanted not in item.text().casefold())

    def _item_of(self, name: str) -> QListWidgetItem | None:
        for row in range(self.folder_list.count()):
            if self.folder_list.item(row).data(Qt.ItemDataRole.UserRole) == name:
                return self.folder_list.item(row)
        return None

    def _next_item(self, after: QListWidgetItem | None) -> QListWidgetItem | None:
        """The next visible folder that still needs a decision, wrapping around."""
        total = self.folder_list.count()
        start = self.folder_list.row(after) + 1 if after else 0
        for step in range(total):
            item = self.folder_list.item((start + step) % total)
            if not item.isHidden() and self.folders[item.data(Qt.ItemDataRole.UserRole)].status == TODO:
                return item
        return None

    def _folder_menu(self, position) -> None:
        item = self.folder_list.itemAt(position)
        if item:
            self.folder_menu(item.data(Qt.ItemDataRole.UserRole)).exec(
                self.folder_list.viewport().mapToGlobal(position))

    def folder_menu(self, name: str) -> QMenu:
        menu = QMenu(self)
        menu.addAction("Open folder", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(os.path.join(self.base, name))))
        menu.addAction("Copy name", lambda: QGuiApplication.clipboard().setText(name))
        return menu

    # -------------------------------------------------------- one folder

    def _folder_clicked(self, item: QListWidgetItem | None) -> None:
        self._show_folder(self.folders[item.data(Qt.ItemDataRole.UserRole)] if item else None)

    def _show_folder(self, folder: Folder | None) -> None:
        """Start afresh with a folder; nothing of the previous one survives this."""
        self._ticket += 1
        self._search_timer.stop()
        self.current = folder
        self._clear_result()
        self.retry_button.hide()
        self.step2.set_active(folder is not None)
        for widget in (self.search_edit, self.search_button, self.result_list, self.skip_button):
            widget.setEnabled(folder is not None)
        self.search_edit.setText(folder.parsed.title if folder else "")
        self.old_name.setText(clean(folder.parsed.name) if folder else "No folder chosen")
        if folder is None:
            self.search_status.setText("Results appear here once you choose a folder.")
        elif folder.status == PLANNED and folder.result:
            self._restore(folder)
        else:
            self.search_status.setText("Searching VNDB…")
            self._search_timer.start()

    def _restore(self, folder: Folder) -> None:
        """Open a planned folder again, exactly as it was added."""
        self._show_result(folder.result, choose=False)
        self.candidate, self.releases, self.release = folder.candidate, folder.releases, folder.release
        self.parts = folder.parts
        self.result_list.blockSignals(True)
        self.result_list.setCurrentRow(folder.result.candidates.index(folder.candidate))
        self.result_list.blockSignals(False)
        self._fill_releases()
        self._fill_fields()
        self._update_preview()
        self._load_genres()

    def _clear_result(self) -> None:
        self.result = None
        self.covers.forget_waiting()
        self.result_list.blockSignals(True)
        self.result_list.clear()
        self.result_list.blockSignals(False)
        self._clear_name()

    def _clear_name(self) -> None:
        self.candidate, self.releases, self.release, self.parts = None, [], None, None
        self._fill_genres([])
        self._fill_releases()
        self._fill_fields()
        self._update_preview()

    # --------------------------------------------------- step 2: searching

    def _find_current(self) -> None:
        """Automatic search for the chosen folder."""
        folder = self.current
        if folder is None:
            return
        self._ticket += 1
        self._clear_result()
        self.retry_button.hide()
        self.search_status.setText("Searching VNDB…")
        self._when_done(self.client.submit_find(folder.parsed), self._search_done)
        # Look up the next folder in the meantime, so that it opens at once.
        following = self._next_item(self.folder_list.currentItem())
        if following:
            ahead = self.client.submit_find(self.folders[following.data(Qt.ItemDataRole.UserRole)].parsed)
            self._when_done(ahead, self._load_covers_ahead)

    def _load_covers_ahead(self, result: SearchResult | None, _error: str) -> None:
        for candidate in (result.candidates if result else [])[:COVERS_AHEAD]:
            image = candidate.vn.get("image")
            if not is_withheld(image, self.options.cover_mode):
                self.covers.load_ahead(cover_url(image))

    def search(self) -> None:
        """Search for what the user typed."""
        query = self.search_edit.text().strip()
        if self.current is None or not query:
            return
        self._search_timer.stop()
        self._ticket += 1
        self._clear_result()
        self.retry_button.hide()
        self.search_status.setText("Searching VNDB…")
        self._when_done(self.client.submit_search(query, self.current.parsed), self._search_done)

    def _search_done(self, result: SearchResult | None, error: str) -> None:
        if error:
            self.search_status.setText(error)
            self.retry_button.show()
            return
        self._show_result(result, choose=True)

    def _show_result(self, result: SearchResult, choose: bool) -> None:
        self.result = result
        found = result.candidates
        if not found:
            self.search_status.setText(f"No results for “{clean(result.query)}”. "
                                       "Try a shorter title, the original title, or a VNDB ID.")
            self.search_edit.setFocus()
            return
        self.search_status.setText(f"{count(len(found), 'result')} for “{clean(result.query)}”")
        self.result_list.blockSignals(True)
        for candidate in found:
            tile = ResultTile(candidate, self.covers, self.options.cover_mode, self.options.cover_size)
            tile.details.connect(self.show_details)
            item = QListWidgetItem()
            item.setSizeHint(tile.sizeHint())
            item.setData(Qt.ItemDataRole.AccessibleTextRole, candidate.title)
            self.result_list.addItem(item)
            self.result_list.setItemWidget(item, tile)
        self.result_list.setCurrentRow(-1)
        self.result_list.blockSignals(False)
        clear_lead = len(found) == 1 or found[0].score - found[1].score >= CLEAR_LEAD
        if choose and found[0].score >= CONFIDENT and clear_lead:
            self.result_list.setCurrentRow(0)
        elif choose:
            advice = "Pick the one that fits." if len(found) > 1 else "Not a certain match, so check it first."
            self.search_status.setText(f"{self.search_status.text()}. {advice}")

    def _result_clicked(self, row: int) -> None:
        if self.result and 0 <= row < len(self.result.candidates):
            self._pick(self.result.candidates[row])

    def show_details(self, candidate: Candidate) -> None:
        def load(vn_id: str, callback) -> None:
            self._when_done(self.client.submit_details(vn_id), callback)
        found = self.result.candidates
        dialog = DetailsDialog(found, found.index(candidate), self.covers, self.options.cover_mode, load,
                               self.settings, self)
        chosen = dialog.exec()
        dialog.deleteLater()
        if chosen:
            self.result_list.setCurrentRow(dialog.index)

    # --------------------------------------------------- step 3: the name

    def _pick(self, candidate: Candidate) -> None:
        self._ticket += 1
        self._clear_name()
        self.candidate = candidate
        self.new_name.setText("Loading releases…")
        folder = self.current
        self._when_done(self.client.submit_releases(candidate.vn, folder.parsed.date), self._releases_done)

    def _releases_done(self, releases: list[dict] | None, error: str) -> None:
        self.releases = releases or []
        self.release = self.releases[0] if self.releases else None
        self.parts = suggest_parts(self.current.parsed, self.base, self.candidate.vn, self.release)
        original = self.candidate.vn.get("alttitle")
        if self.options.original_titles and original:
            self.parts = replace(self.parts, title=original)
        self._fill_releases()
        self._fill_fields()
        self._update_preview(f"{error} The date and producer come from the VN entry instead." if error else "")
        self._load_genres()

    def _load_genres(self) -> None:
        self._when_done(self.client.submit_details(self.candidate.id), self._genres_done)

    def _genres_done(self, details: dict | None, _error: str) -> None:
        if self.parts is not None:                       # without them, there is simply nothing to suggest
            self._fill_genres(genres(details or {}))
            self._sync_buttons()

    def _fill_releases(self) -> None:
        self._filling = True
        self.release_box.clear()
        for release in self.releases:
            types = {v.get("rtype") for v in release.get("vns") or []} - {"complete", None}
            notes = [*sorted(types), *["patch"] * bool(release.get("patch")),
                     *["unofficial"] * (not release.get("official", True))]
            text = f"{release.get('released') or 'No date'}  {clean(release.get('title') or 'Untitled')}"
            text += f" ({', '.join(notes)})" if notes else ""
            self.release_box.addItem(text)
            self.release_box.setItemData(self.release_box.count() - 1, text, Qt.ItemDataRole.ToolTipRole)
        if self.release in self.releases:
            self.release_box.setCurrentIndex(self.releases.index(self.release))
        self._filling = False

    def _fill_fields(self) -> None:
        self._filling = True
        parts = self.parts
        for edit, text in (
            (self.title_edit, parts.title if parts else ""), (self.producer_edit, parts.producer if parts else ""),
            (self.date_edit, parts.date if parts else ""), (self.flags_edit, ", ".join(parts.flags) if parts else ""),
            (self.tags_edit, ", ".join(parts.tags) if parts else ""),
        ):
            edit.setText(text)
        self._filling = False

    def _fields_edited(self) -> None:
        if self.parts is None or self._filling:
            return
        self.parts = replace(
            self.parts, title=self.title_edit.text(), producer=self.producer_edit.text(),
            date=self.date_edit.text().strip(), flags=tuple(split_list(self.flags_edit.text())),
            tags=tuple(split_list(self.tags_edit.text())))
        self._update_preview()

    def _release_chosen(self, index: int) -> None:
        if self._filling or self.parts is None or not 0 <= index < len(self.releases):
            return
        before, self.release = self.release, self.releases[index]
        self.parts = follow_release(self.parts, self.current.parsed, self.base, self.candidate.vn, before, self.release)
        self._fill_fields()
        self._update_preview()

    def _original_toggled(self, on: bool) -> None:
        if self._filling or self.parts is None:
            return
        vn = self.candidate.vn
        self.parts = replace(self.parts, title=vn["alttitle"] if on else self.candidate.title)
        self._fill_fields()
        self._update_preview()

    def _flag_toggled(self, flag: str, on: bool) -> None:
        if self.parts is None:
            return
        flags = [f for f in self.parts.flags if f != flag]
        if on:
            flags.append(flag)
        self.parts = replace(self.parts, flags=tuple(flags))
        self._fill_fields()
        self._update_preview()

    def _genre_toggled(self, name: str, on: bool) -> None:
        if self.parts is None:
            return
        tags = [t for t in self.parts.tags if t != name]
        self.parts = replace(self.parts, tags=tuple([*tags, name] if on else tags))
        self._fill_fields()
        self._update_preview()

    def _sync_buttons(self) -> None:
        for buttons, chosen in ((self.flag_buttons, self.parts.flags if self.parts else ()),
                                (self.genre_buttons, self.parts.tags if self.parts else ())):
            for name, toggle in buttons.items():
                toggle.setChecked(name in chosen)

    def _problem(self) -> str:
        """Why the current name can't be added to the plan, or ""."""
        date = self.parts.date
        if "date" in self.options.layout.parts and not is_date(date) and date != UNKNOWN_DATE:
            return "The date needs six digits such as 040428, or the word Unknown."
        return plan_problem(self.base, self.current.parsed.name, self.parts.build(self.options.layout), self.plan())

    def _warnings(self) -> list[str]:
        parsed, vn, parts = self.current.parsed, self.candidate.vn, self.parts
        texts = []
        if score(vn, parsed.title, parsed.date, parsed.producer) < 0.6:
            texts.append(f"“{self.candidate.title}” does not look like this folder's name. "
                         "Check that it is really the same visual novel.")
        if parsed.date and parts.date != parsed.date:
            texts.append(f"The folder said {parsed.date}. Pick another release or change the date if that was right.")
        if lost := dropped_notes(parsed, parts.flags):
            texts.append(f"Left out of the new name: {', '.join(lost)}")
        if os.name == "nt":
            texts.append(long_path_warning(os.path.join(self.base, parsed.name), parts.build(self.options.layout)))
        return [clean(t) for t in texts if t]

    def _update_preview(self, extra: str = "") -> None:
        """Bring everything in step 3 in line with ``self.parts``."""
        ready = self.parts is not None
        planned = self.current is not None and self.current.status == PLANNED
        self.step3.set_active(ready)
        self.fields.setEnabled(ready)
        self.release_box.setEnabled(ready and len(self.releases) > 1)
        self.remove_button.setVisible(planned)
        self.skip_button.setVisible(not planned)
        self.add_button.setText("Update plan" if planned else "Add to plan")

        self._sync_buttons()
        facts = release_text(self.release)
        self.release_facts.setText(clean(facts))
        self.release_facts.setVisible(bool(facts))
        hint = adult_hint(self.parts, self.current.parsed, self.base, self.candidate.vn, self.release,
                          self.releases) if ready else ""
        self.adult_hint.setText(hint)
        self.adult_hint.setVisible(bool(hint))
        original = self.candidate.vn.get("alttitle") if self.candidate else None
        self._filling = True
        self.original_check.setVisible(bool(ready and original and original != self.candidate.title))
        self.original_check.setChecked(bool(ready and original and self.parts.title == original))
        self._filling = False

        if not ready:
            self.new_name.setText("Appears once you pick a visual novel" if self.current else "")
            self.problem.hide()
            self.warnings.hide()
            self.add_button.setEnabled(False)
            return
        self.new_name.setText(colored_name(self.parts, self.options.layout))
        unchanged = self.parts.build(self.options.layout) == self.current.parsed.name
        problem = "This folder already has exactly this name." if unchanged else self._problem()
        self.problem.setText(problem)
        self.problem.setStyleSheet(f"color: {theme().ok if unchanged else theme().danger}")
        self.problem.setVisible(bool(problem))
        warnings = [extra] * bool(extra) + self._warnings()
        self.warnings.setText("\n".join(warnings))
        self.warnings.setStyleSheet(f"color: {theme().warn}")
        self.warnings.setVisible(bool(warnings))
        self.add_button.setEnabled(not problem)

    # ------------------------------------------------------------ the plan

    def plan(self) -> list[PlannedRename]:
        return [f.planned for f in self.folders.values() if f.planned]

    def add_to_plan(self) -> None:
        folder = self.current
        if folder is None or self.parts is None or self._problem():
            return
        new = self.parts.build(self.options.layout)
        folder.planned = PlannedRename(self.base, folder.parsed.name, new)
        folder.result, folder.candidate, folder.parts = self.result, self.candidate, self.parts
        folder.releases, folder.release = self.releases, self.release
        self._decide(folder, PLANNED)

    def skip(self) -> None:
        if self.current:
            self._decide(self.current, SKIPPED)

    def remove_from_plan(self) -> None:
        folder = self.current
        if folder:
            folder.planned = None
            folder.status = TODO
            self._show_status(self._item_of(folder.parsed.name), folder)
            self._update_plan_bar()
            self._update_preview()

    def _decide(self, folder: Folder, status: str) -> None:
        """Record a decision and move on to the next open folder."""
        folder.status = status
        item = self._item_of(folder.parsed.name)
        self._show_status(item, folder)
        self._update_plan_bar()
        following = self._next_item(item)
        if following:
            self.folder_list.setCurrentItem(following)
            return
        self._show_folder(folder)
        if self.plan():
            self.notice.say("That was the last folder. Review the plan to rename.", "ok", "Review plan…", self.review)

    def _update_plan_bar(self) -> None:
        number = len(self.plan())
        open_folders = sum(f.status == TODO for f in self.folders.values())
        self.step4.set_active(number > 0)
        self.review_button.setEnabled(number > 0)
        text = f"{count(number, 'folder')} in the plan, {open_folders} still to look at" if self.folders else ""
        self.plan_label.setText(text + (". Nothing has been renamed yet." if number else ""))

    # ----------------------------------------------- step 4 and the dialogs

    def review(self) -> None:
        if not self.plan():
            return
        vn_ids = {f.parsed.name: f.candidate.id for f in self.folders.values() if f.planned and f.candidate}
        dialog = ReviewDialog(self.plan(), vn_ids, self.history, self.options.shortcuts, self)
        dialog.exec()
        if not dialog.finished_run:
            return
        for item in dialog.renamed:
            self.folders.pop(item.old, None)
        self.current = None
        self.rescan()
        if dialog.renamed:
            self.notice.say(f"{count(len(dialog.renamed), 'folder')} renamed.", "ok", "Undo…", self.show_history)

    def show_history(self) -> None:
        dialog = HistoryDialog(self.history, self)
        dialog.exec()
        if dialog.changed:
            self.rescan()

    def show_options(self) -> None:
        dialog = OptionsDialog(self.options, self)
        if not dialog.exec():
            return
        before, self.options = self.options, dialog.options()
        self.options.save(self.settings)
        for cover in self.result_list.findChildren(Cover):
            cover.set_mode(self.options.cover_mode)
        self._fill_flag_buttons()
        self._sync_buttons()
        if before.layout == self.options.layout:
            return
        # The format changed, so names that were planned earlier no longer fit it.
        dropped = len(self.plan())
        for folder in self.folders.values():
            folder.planned = None
            if folder.status == PLANNED:
                folder.status = TODO
        self.rescan()
        if dropped:
            self.notice.say(f"The name format changed, so {count(dropped, 'folder')} left the plan. "
                            "Please add them again.", "warn")

    def _ask(self, title: str, text: str, action: str) -> bool:
        """A question where doing nothing is the default."""
        box = QMessageBox(QMessageBox.Icon.Warning, title, text, parent=self)
        yes = box.addButton(action, QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))
        box.exec()
        return box.clickedButton() is yes

    def closeEvent(self, event) -> None:
        if self.plan() and not self._ask(
                "Quit without renaming?", f"{count(len(self.plan()), 'planned rename')} will be forgotten. "
                "Nothing has been renamed yet.", "Quit"):
            event.ignore()
            return
        self.settings.setValue("windowPlace", self.saveGeometry())
        self.settings.setValue("columnWidths", self.splitter.saveState())
        self._ticket += 1
        self._search_timer.stop()
        self.client.close()
        self.covers.close()
        event.accept()
