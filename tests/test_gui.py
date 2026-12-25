"""Drives the real window without showing it. Skipped if PyQt6 is missing."""

import dataclasses
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PyQt6.QtCore import QBuffer, QEvent, QPoint, QPointF, QSettings, Qt
    from PyQt6.QtGui import QImage, QWheelEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QLabel
except ImportError as error:
    raise unittest.SkipTest(f"PyQt6 is not available: {error}")

from tests.fake_vndb import FakeVndb
from tests.test_vnrename import tree
from vnrename import vndb
from vnrename.gui import covers, details, dialogs, style, window as window_module
from vnrename.gui.window import MainWindow
from vnrename.naming import NameLayout
from vnrename.renamer import SHORTCUT_NAME, History

app = QApplication.instance() or QApplication([])


def _png():
    image, buffer = QImage(4, 6, QImage.Format.Format_RGB32), QBuffer()
    image.fill(0x336699)
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


PNG = _png()


def action(menu, text):
    return next(a for a in menu.actions() if a.text() == text)


class GuiCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.base = self.temp / "library"
        self.base.mkdir()
        self.history = History(str(self.temp / "state" / "history.jsonl"))
        self.fake = FakeVndb().__enter__()
        self.addCleanup(self.fake.__exit__)
        # PyQt reports errors inside button clicks here; make them fail the test.
        errors = []
        self.addCleanup(lambda: self.assertEqual(errors, []))
        hook = mock.patch.object(sys, "excepthook", lambda kind, error, trace: errors.append(repr(error)))
        hook.start()
        self.addCleanup(hook.stop)
        for patch in (mock.patch.object(vndb, "API_URL", self.fake.url), mock.patch.object(vndb, "ATTEMPTS", 1)):
            patch.start()
            self.addCleanup(patch.stop)

    def open(self, *folders):
        for name in folders:
            (self.base / name).mkdir()
            (self.base / name / "game.dat").write_text(name)
        self.settings = QSettings(str(self.temp / "settings.ini"), QSettings.Format.IniFormat)
        self.window = window = MainWindow(self.settings, self.history)
        window.show()
        self.addCleanup(self._close, window)
        if folders:
            window.open_library(str(self.base))
        return window

    def details_of(self, act, row=0):
        """Open the details and let ``act(dialog)`` play the user; its result closes the window."""
        def run(dialog):
            dialog.show()
            result = act(dialog)
            dialog.done(int(bool(result)))
            return int(bool(result))
        with mock.patch.object(details.DetailsDialog, "exec", run):
            self.window.show_details(self.window.result.candidates[row])

    @staticmethod
    def _close(window):
        for folder in window.folders.values():
            folder.planned = None                        # otherwise closing asks a question
        window.close()
        window.deleteLater()                             # or every later test restyles it as well
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def wait(self, condition, seconds=5):
        end = time.monotonic() + seconds
        while not condition():
            self.assertLess(time.monotonic(), end, "waited too long")
            app.processEvents()
            time.sleep(0.005)

    def click(self, widget):
        self.assertTrue(widget.isEnabled(), "the button can't be used")
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)

    def go_to(self, name):
        self.window.folder_list.setCurrentItem(self.window._item_of(name))

    def wait_for_name(self):
        self.wait(lambda: self.window.parts is not None)
        return self.window.parts.build(self.window.options.layout)

    def review(self, act):
        """Open the review and let ``act(dialog)`` play the user."""
        def run(dialog):
            act(dialog)
            return 0
        with mock.patch.object(dialogs.ReviewDialog, "exec", run):
            self.window.review()

    def names(self):
        return sorted(os.listdir(self.base))


class FlowTests(GuiCase):
    def test_plan_review_rename_undo(self):
        window = self.open("CLANNAD", "Fate stay night {18+}")
        before = tree(self.base)
        self.wait_for_name()                             # a clear match is chosen by itself
        self.click(window.add_button)
        self.assertEqual(window.current.parsed.name, "Fate stay night {18+}")
        self.wait_for_name()
        self.click(window.add_button)
        self.assertEqual(tree(self.base), before)        # still only a plan
        self.review(lambda dialog: self.click(dialog.run_button))
        self.assertEqual(self.names(), ["[Key][040428][L5] Clannad", "[TYPE-MOON][040130][L5] Fate-stay night {18+}"])
        self.assertEqual(window.plan(), [])
        dialog = dialogs.HistoryDialog(self.history, window)
        dialog.undo()
        self.assertEqual(tree(self.base), before)

    def test_leaving_the_review_renames_nothing(self):
        window = self.open("CLANNAD")
        self.wait_for_name()
        self.click(window.add_button)
        self.review(lambda dialog: dialog.reject())
        self.review(lambda dialog: QTest.keyClick(dialog, Qt.Key.Key_Return))    # Enter goes back
        self.assertEqual(self.names(), ["CLANNAD"])
        self.assertEqual(len(window.plan()), 1)

    def test_unticked_folders_stay(self):
        window = self.open("CLANNAD", "Kanon")
        for _ in range(2):
            self.wait_for_name()
            self.click(window.add_button)

        def act(dialog):
            dialog.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
            self.click(dialog.run_button)
        self.review(act)
        self.assertEqual(self.names(), ["CLANNAD", "[Key][990604][L4] Kanon"])
        self.assertEqual([p.old for p in window.plan()], ["CLANNAD"])


class OldBugTests(GuiCase):
    """Each of these went wrong in the first version of the GUI."""

    def test_another_folder_never_keeps_the_previous_vn(self):
        window = self.open("CLANNAD", "Qwertz")
        self.wait_for_name()
        self.go_to("Qwertz")
        self.assertIsNone(window.parts)
        self.assertFalse(window.add_button.isEnabled())
        window.flag_buttons["♫"].click()
        window.add_to_plan()
        self.wait(lambda: window.result is not None)
        self.assertFalse(window.add_button.isEnabled())
        self.assertEqual(window.plan(), [])

    def test_late_answers_are_ignored(self):
        window = self.open("CLANNAD", "Qwertz")
        self.wait(lambda: window.result is not None)     # releases are now on their way
        self.go_to("Qwertz")
        self.wait(lambda: window.result is not None and window.result.query == "Qwertz")
        self.assertIsNone(window.parts)

    def test_existing_folder_blocks_the_name(self):
        window = self.open("CLANNAD", "[Key][040428][L5] Clannad")
        self.wait_for_name()
        self.assertIn("already exists", window.problem.text())
        self.assertFalse(window.add_button.isEnabled())

    def test_nothing_chosen(self):
        window = self.open()
        window.search_edit.setText("Kanon")
        for action in (window.search, window.add_to_plan, window.skip, window.remove_from_plan, window.review,
                       window.rescan):
            action()

    def test_covers_without_votes_are_hidden(self):
        self.assertTrue(covers.is_sensitive({"url": "x"}))
        self.assertTrue(covers.is_sensitive({"sexual": 0, "violence": 1.5}))
        self.assertFalse(covers.is_sensitive({"sexual": 0.2, "violence": 0}))
        self.assertFalse(covers.is_sensitive(None))

    def test_a_cover_that_fails_does_not_stay_loading(self):
        window, url = self.open(), "https://t.vndb.org/x.jpg"
        with mock.patch.object(covers.requests.Session, "get", side_effect=OSError("offline")):
            window.covers.get(url)
            self.wait(lambda: window.covers.failed(url))
        with mock.patch.object(covers.requests.Session, "get") as get:
            for other in ("https://example.com/x.jpg", "https://evilvndb.org/x.jpg", "http://t.vndb.org/x.jpg"):
                window.covers.get(other)                 # only VNDB's own pictures are fetched
                self.wait(lambda: window.covers.failed(other))
            get.assert_not_called()

    def test_original_title_comes_from_the_original_language(self):
        window = self.open("Saya no Uta")
        self.wait_for_name()
        window.original_check.click()
        self.assertEqual(self.wait_for_name(), "[Nitroplus][031226][L2] 沙耶の唄 {18+}")


class CoverTests(GuiCase):
    """The loader, with downloads that finish only when a test allows it."""

    def setUp(self):
        super().setUp()
        self.started, self.gate = [], threading.Event()
        self.addCleanup(self.gate.set)

        def download(loader, url):
            self.started.append(url)
            self.gate.wait(5)
            image = QImage(100, 140, QImage.Format.Format_RGB32)
            image.fill(0x336699)
            return image
        for patch in (mock.patch.object(covers.CoverLoader, "_download", download),
                      mock.patch.object(covers, "WORKERS", 1)):
            patch.start()
            self.addCleanup(patch.stop)
        self.loader = covers.CoverLoader()
        self.addCleanup(self.loader.close)

    def test_visible_covers_go_first(self):
        self.loader.load_ahead("first")
        self.wait(lambda: self.started)                  # the only worker is busy now
        for url in ("ahead1", "ahead2", "ahead3"):
            self.loader.load_ahead(url)
        self.loader.get("visible")
        self.loader.get("ahead3")                        # became visible in the meantime
        self.gate.set()
        self.wait(lambda: len(self.loader._pictures) == 5)
        self.assertEqual(self.started, ["first", "ahead3", "visible", "ahead1", "ahead2"])

    def test_outdated_requests_are_dropped_and_can_return(self):
        self.loader.get("first")
        self.wait(lambda: self.started)
        self.loader.get("gone")
        self.loader.load_ahead("next")
        self.loader.forget_waiting()
        self.gate.set()
        self.wait(lambda: len(self.loader._pictures) == 2)
        self.assertEqual(self.started, ["first", "next"])
        self.loader.get("gone")
        self.wait(lambda: self.loader.get("gone") is not None)

    def test_memory_is_limited(self):
        self.gate.set()
        with mock.patch.object(covers, "MAX_MEMORY", 3 * 100 * 140 * 4):
            for number in range(8):
                self.loader.get(str(number))
                self.wait(lambda: self.loader.get(str(number)) is not None)
        self.assertEqual(list(self.loader._pictures), ["5", "6", "7"])

    def test_completely_hidden_covers_are_not_downloaded(self):
        self.gate.set()
        cover = covers.Cover(self.loader, 60, 80, covers.COVER)
        cover.show_image({"url": "adult", "sexual": 2, "violence": 0})
        cover.grab()
        self.assertEqual(self.started, [])
        cover.set_mode(covers.BLUR)
        cover.grab()
        self.wait(lambda: self.loader.get("adult") is not None)

    def test_large_cover_starts_with_the_small_one(self):
        self.gate.set()
        image = {"url": "large", "thumbnail": "small", "sexual": 0, "violence": 0}
        self.loader.get("small")
        self.wait(lambda: self.loader.get("small") is not None)
        self.gate.clear()
        cover = covers.Cover(self.loader, 220, 310)
        cover.show_image(image, large=True)
        cover.grab()
        self.assertEqual(cover._ready[0][0], "small")
        self.gate.set()
        self.wait(lambda: self.loader.get("large") is not None)
        cover.grab()
        self.assertEqual(cover._ready[0][0], "large")


class EditingTests(GuiCase):
    def test_fields_flags_and_release(self):
        window = self.open("CLANNAD {18+}")
        self.wait_for_name()
        window.release_box.setCurrentIndex(1)
        for flag in ("♫", "★", "♫"):                     # the second click takes it off again
            window.flag_buttons[flag].click()
        window.tags_edit.clear()
        QTest.keyClicks(window.tags_edit, "Drama, Romance")
        self.assertEqual(self.wait_for_name(), "[Key][080229][L5] Clannad {18+, ★} (Drama, Romance)")
        window.date_edit.selectAll()
        QTest.keyClicks(window.date_edit, "040231")
        self.assertIn("six digits", window.problem.text())
        self.assertFalse(window.add_button.isEnabled())

    def test_planned_folder_can_be_changed_and_removed(self):
        window = self.open("CLANNAD", "Kanon")
        self.wait_for_name()
        QTest.keyClicks(window.tags_edit, "Drama")
        self.click(window.add_button)
        self.go_to("CLANNAD")
        self.assertEqual(self.wait_for_name(), "[Key][040428][L5] Clannad (Drama)")
        QTest.keyClicks(window.tags_edit, "s")
        self.click(window.add_button)
        self.assertEqual(window.plan()[0].new, "[Key][040428][L5] Clannad (Dramas)")
        self.go_to("CLANNAD")
        self.click(window.remove_button)
        self.assertEqual(window.plan(), [])

    def test_wrong_title_gives_a_warning(self):
        window = self.open("Kanon")
        self.wait_for_name()
        window.search_edit.setText("Saya no Uta")
        self.click(window.search_button)
        self.wait(lambda: window.parts and window.parts.title == "Saya no Uta")
        self.assertIn("does not look like", window.warnings.text())

    def test_outage_and_retry(self):
        self.fake.failures = [500]
        window = self.open("Kanon")
        self.wait(lambda: not window.retry_button.isHidden())
        self.assertIn("server problem", window.search_status.text())
        self.click(window.retry_button)
        self.wait_for_name()

    def test_html_in_folder_names_is_shown_literally(self):
        if os.name == "nt":
            self.skipTest("Windows does not allow < and > in names")
        window = self.open("<b>Kanon<!--")
        self.assertEqual(window.old_name.text(), "<b>Kanon<!--")
        self.assertEqual(window.old_name.textFormat(), Qt.TextFormat.PlainText)


def texts(dialog):
    return "\n".join(w.text() for w in dialog._scroll.widget().findChildren(QLabel))


class DetailsTests(GuiCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(covers.CoverLoader, "_fetch", lambda loader, url: self.fetched(url))
        patch.start()
        self.addCleanup(patch.stop)

    def fetched(self, url):
        return b"" if "broken" in url else PNG

    def test_facts_and_pictures(self):
        self.open("CLANNAD")
        self.wait_for_name()

        def look(dialog):
            self.wait(lambda: "Story" in texts(dialog))
            shown = texts(dialog)
            for part in ("8.7", "from 12,345 votes", "Very long", "about 78 hours", "2004-04-28", "Japanese (original)",
                         "English", "Windows, PS2", "Drama", "Tomoyo &lt;After&gt;", "[From the site]"):
                self.assertIn(part, shown)
            for part in ("The end", "Fan game", "Comedy", "Protagonist", "Sexual Content"):
                self.assertNotIn(part, shown)            # spoilers, unofficial works, noise
            self.assertEqual([t._hidden() for t in dialog._thumbs], [False, False, True])
            QTest.mouseClick(dialog._thumbs[1], Qt.MouseButton.LeftButton)
            self.assertIn("shot1", dialog.picture._url)
            dialog.activateWindow()
            self.wait(dialog.isActiveWindow)
            QTest.keyClick(dialog, Qt.Key.Key_Left)
            self.assertIn("cover", dialog.picture._url)
        self.details_of(look)

    def test_failed_details_still_show_the_basics(self):
        self.open("CLANNAD")
        self.wait_for_name()
        self.wait(lambda: self.window.genre_buttons)
        self.window.client._known_details.clear()
        self.fake.failures = [500]

        def look(dialog):
            self.wait(lambda: "could not be loaded" in texts(dialog))
            self.assertIn("2004-04-28", texts(dialog))
        self.details_of(look)

    def test_paging_and_choosing(self):
        window = self.open("Fate")
        self.wait(lambda: window.result and len(window.result.candidates) == 2)
        other = window.result.candidates[1]

        def look(dialog):
            self.assertFalse(dialog.previous.isEnabled())
            self.click(dialog.next)
            self.assertIs(dialog.candidate, other)
            self.assertFalse(dialog.next.isEnabled())
            return True
        self.details_of(look)
        self.wait_for_name()
        self.assertIs(window.candidate, other)

    def test_answers_after_closing_are_ignored(self):
        self.open("CLANNAD")
        self.wait_for_name()
        waiting = []
        self.window._when_done = lambda future, callback: waiting.append(callback)
        self.details_of(lambda dialog: None)
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        waiting[0]({}, "")

    def test_text_and_picture_grow_with_the_window(self):
        self.open("CLANNAD")
        self.wait_for_name()

        def look(dialog):
            def size():
                app.processEvents()
                title = dialog._scroll.widget().findChild(QLabel, "bigTitle")
                return title.font().pointSizeF(), dialog.picture.height()
            dialog.resize(940, 680)
            small = size()
            dialog.resize(1500, 1080)
            large = size()
            self.assertGreater(large[0], small[0] * 1.4)
            self.assertGreater(large[1], small[1] * 1.4)
        self.details_of(look)
        self.assertEqual(self.settings.value("detailsSize").width(), 1500)

    def test_save_and_copy(self):
        window = self.open("CLANNAD")
        said = []
        window.covers.message.connect(lambda text, kind: said.append((text, kind)))
        cover = covers.Cover(window.covers, 60, 80)
        cover.show_image({"url": "https://t.vndb.org/a.png", "sexual": 0, "violence": 0}, name="Fate/stay night: 1")
        target = self.temp / "my picture.png"
        with mock.patch.object(covers.QFileDialog, "getSaveFileName", return_value=(str(target), "")) as ask:
            action(cover.menu(), "Save picture as…").trigger()
            self.assertEqual(os.path.basename(ask.call_args[0][2]), "Fate-stay night - 1.png")
        self.wait(lambda: said)
        self.assertEqual(target.read_bytes(), PNG)
        action(cover.menu(), "Copy picture").trigger()
        self.wait(lambda: len(said) == 2)
        self.assertEqual(app.clipboard().image().width(), 4)
        window.covers.save("https://t.vndb.org/a.png", str(self.temp / "missing" / "x.png"))
        window.covers.save("https://t.vndb.org/broken.png", str(self.temp / "none.png"))
        self.wait(lambda: len(said) == 4)
        self.assertEqual([kind for _, kind in said], ["ok", "ok", "danger", "danger"])
        self.assertFalse((self.temp / "none.png").exists())
        with mock.patch.object(covers.QFileDialog, "getSaveFileName", return_value=("", "")):
            action(cover.menu(), "Save picture as…").trigger()       # cancelled
        self.assertEqual(len(said), 4)

    def test_flagged_picture_can_be_shown_once(self):
        window = self.open("CLANNAD")
        for mode in (covers.BLUR, covers.COVER):
            cover = covers.Cover(window.covers, 60, 80, mode)
            cover.show_image({"url": "https://t.vndb.org/b.png", "sexual": 2, "violence": 0})
            self.assertFalse(action(cover.menu(), "Save picture as…").isEnabled())
            action(cover.menu(), "Show this picture").trigger()
            self.assertFalse(cover._hidden() or cover._withheld())
            self.assertTrue(action(cover.menu(), "Save picture as…").isEnabled())
            cover.show_image({"url": "https://t.vndb.org/c.png", "sexual": 2, "violence": 0})
            self.assertTrue(cover._hidden())             # the next one is covered again


class ViewTests(GuiCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(lambda: (style.set_look(100, "system"), style.apply_theme(app)))

    def test_sizes_and_colors(self):
        window = self.open("CLANNAD")
        self.wait_for_name()
        normal = app.font().pointSizeF()
        tile = window.result_list.itemWidget(window.result_list.item(0))
        cover = tile.cover.width()
        window.view_actions["text_size", 130].trigger()
        window.view_actions["cover_size", "large"].trigger()
        window.view_actions["colors", "dark"].trigger()
        self.assertAlmostEqual(app.font().pointSizeF(), normal * 1.3, places=1)
        self.assertGreater(tile.cover.width(), cover)
        self.assertGreater(window.result_list.item(0).sizeHint().height(), tile.cover.height())
        self.assertIs(style.theme(), style.DARK)
        self.assertEqual(dialogs.Options.load(self.settings), window.options)
        window._reset_sizes()
        self.assertEqual((tile.cover.width(), window.options.colors), (cover, "dark"))
        for _ in range(9):
            window._step_view("text_size", dialogs.TEXT_SIZES, 1)    # stops at the largest
        self.assertEqual(window.options.text_size, 150)

    def test_ctrl_wheel_resizes_covers(self):
        window = self.open("CLANNAD")
        self.wait_for_name()
        for modifier, expected in ((Qt.KeyboardModifier.NoModifier, "medium"),
                                   (Qt.KeyboardModifier.ControlModifier, "large")):
            app.sendEvent(window.result_list.viewport(), QWheelEvent(
                QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton, modifier,
                Qt.ScrollPhase.NoScrollPhase, False))
            self.assertEqual(window.options.cover_size, expected)


class UtilityTests(GuiCase):
    def test_adult_flag(self):
        window = self.open("Kanon", "Saya no Uta")
        button = window.flag_buttons["18+"]
        self.assertEqual(list(window.flag_buttons)[:2], ["18+", "Uncensored"])
        self.go_to("Saya no Uta")
        self.wait_for_name()
        self.assertTrue(button.isChecked())              # there is no other version
        self.go_to("Kanon")
        self.wait_for_name()
        self.assertFalse(button.isChecked())             # there is, so the user decides
        self.click(button)
        window.release_box.setCurrentIndex(1)
        self.assertEqual(self.wait_for_name(), "[Key][000107][L4] Kanon {18+}")

    def test_getchu_number_is_used_and_kept(self):
        window = self.open("[080229][502245][Key] nobody finds this title")
        self.assertEqual(self.wait_for_name(), "[Key][080229][L5] Clannad [Getchu-502245]")
        self.assertEqual(window.search_status.text(), "1 result for “Getchu 502245”")
        self.assertNotIn("Left out", window.warnings.text())

    def test_layout_saved_by_an_older_version(self):
        self.open()
        self.settings.setValue("nameLayout", "date,title")
        options = dialogs.Options.load(self.settings)
        self.assertEqual(options.layout.parts, ("date", "title", "getchu"))
        without = dataclasses.replace(options, layout=NameLayout(("date", "title")))
        without.save(self.settings)                      # taken out on purpose, so it stays out
        self.assertEqual(dialogs.Options.load(self.settings), without)

    def test_tag_placeholder_fits_what_is_offered(self):
        window = self.open("CLANNAD")
        self.wait(lambda: window.genre_buttons)
        self.assertEqual(window.tags_edit.placeholderText(), "Pick below or type your own")
        window._fill_genres([])
        self.assertEqual(window.tags_edit.placeholderText(), "Your own, separated by commas")

    def test_color_choice_of_version_2_2_is_kept(self):
        self.open()
        self.settings.setValue("colours", "dark")
        self.assertEqual(dialogs.Options.load(self.settings).colors, "dark")

    def test_genres_become_tags(self):
        window = self.open("CLANNAD", "Kanon")
        self.wait_for_name()
        self.wait(lambda: window.genre_buttons)
        self.assertEqual(list(window.genre_buttons), ["Romance", "Drama"])
        self.click(window.genre_buttons["Drama"])
        self.assertEqual(self.wait_for_name(), "[Key][040428][L5] Clannad (Drama)")
        self.click(window.add_button)
        self.wait_for_name()
        self.assertEqual(list(window.genre_buttons), [])                 # nothing of the previous folder
        self.go_to("CLANNAD")
        self.wait(lambda: window.genre_buttons)
        self.assertTrue(window.genre_buttons["Drama"].isChecked())

    def test_own_flag_buttons(self):
        window = self.open("CLANNAD")
        self.wait_for_name()

        def change(dialog):
            dialog.own_flags.setText("Android, 18+, R&D")
            return 1
        with mock.patch.object(dialogs.OptionsDialog, "exec", change):
            window.show_options()
        self.assertEqual(list(window.flag_buttons)[-2:], ["Android", "R&D"])
        self.click(window.flag_buttons["Android"])
        self.assertEqual(self.wait_for_name(), "[Key][040428][L5] Clannad {Android}")

    def test_vndb_id_finds_the_same_visual_novel_again(self):
        window = self.open("[Someone][VNDB-v33] A name nobody can find")
        self.assertEqual(self.wait_for_name(), "[Key][990604][L4] Kanon")
        self.assertEqual(window.search_status.text(), "1 result for “v33”")

    def test_release_line_and_folder_menu(self):
        window = self.open("CLANNAD")
        self.wait_for_name()
        self.assertEqual(window.release_facts.text(), "Japanese, Windows")
        with mock.patch.object(window_module.QDesktopServices, "openUrl") as show:
            action(window.folder_menu("CLANNAD"), "Open folder").trigger()
        self.assertEqual(Path(show.call_args[0][0].toLocalFile()), self.base / "CLANNAD")
        action(window.folder_menu("CLANNAD"), "Copy name").trigger()
        self.assertEqual(app.clipboard().text(), "CLANNAD")


class OptionTests(GuiCase):
    def test_options_are_remembered_and_broken_ones_ignored(self):
        self.open()
        chosen = dialogs.Options("cover", True, True, NameLayout(("title", "date", "vndb")), ("Android",), 115, "large", "dark")
        chosen.save(self.settings)
        self.assertEqual(dialogs.Options.load(self.settings), chosen)
        self.settings.setValue("nameParts", "date,rubbish")
        self.settings.setValue("coverMode", 7)
        for key in ("textSize", "coverSize", "colors"):
            self.settings.setValue(key, "rubbish")
        loaded = dialogs.Options.load(self.settings)
        self.assertEqual((loaded.layout, loaded.cover_mode), (NameLayout(), "blur"))
        self.assertEqual((loaded.text_size, loaded.cover_size, loaded.colors), (100, "medium", "system"))

    def test_changing_the_format_empties_the_plan(self):
        window = self.open("CLANNAD")
        self.wait_for_name()
        self.click(window.add_button)

        def change(dialog):
            dialog.editor.takeItem(2)                    # leave the length out
            return 1
        with mock.patch.object(dialogs.OptionsDialog, "exec", change):
            window.show_options()
        self.assertEqual(window.plan(), [])
        self.assertEqual(self.wait_for_name(), "[Key][040428] Clannad")

    def test_shortcut_is_optional(self):
        for on in (False, True):
            with self.subTest(on=on):
                for old in self.names():
                    (self.base / old / "game.dat").unlink()
                    (self.base / old).rmdir()
                window = self.open("CLANNAD")
                window.options.shortcuts = on
                self.wait_for_name()
                self.click(window.add_button)
                self.review(lambda dialog: self.click(dialog.run_button))
                link = self.base / "[Key][040428][L5] Clannad" / SHORTCUT_NAME
                self.assertEqual(link.exists(), on)

    def test_dangerous_library_is_refused(self):
        window = self.open("CLANNAD")
        window.open_library(os.environ.get("ProgramFiles", "/etc"))
        self.assertIn("system folder", window.notice.text())
        self.assertEqual(window.base, str(self.base))


if __name__ == "__main__":
    unittest.main()
