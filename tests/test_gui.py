"""Drives the real window without showing it. Skipped if PyQt6 is missing."""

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
    from PyQt6.QtCore import QSettings, Qt
    from PyQt6.QtGui import QImage
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication
except ImportError as error:
    raise unittest.SkipTest(f"PyQt6 is not available: {error}")

from tests.fake_vndb import FakeVndb
from tests.test_vnrename import tree
from vnrename import vndb
from vnrename.gui import covers, dialogs
from vnrename.gui.window import MainWindow
from vnrename.naming import NameLayout
from vnrename.renamer import SHORTCUT_NAME, History

app = QApplication.instance() or QApplication([])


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

    @staticmethod
    def _close(window):
        for folder in window.folders.values():
            folder.planned = None                        # otherwise closing asks a question
        window.close()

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
        self.assertEqual(self.wait_for_name(), "[Nitroplus][031226][L2] 沙耶の唄")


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


class OptionTests(GuiCase):
    def test_options_are_remembered_and_broken_ones_ignored(self):
        self.open()
        chosen = dialogs.Options("cover", True, True, NameLayout(("title", "date")))
        chosen.save(self.settings)
        self.assertEqual(dialogs.Options.load(self.settings), chosen)
        self.settings.setValue("nameLayout", "date,rubbish")
        self.settings.setValue("coverMode", 7)
        loaded = dialogs.Options.load(self.settings)
        self.assertEqual((loaded.layout, loaded.cover_mode), (NameLayout(), "blur"))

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
