"""Run with:  python -m unittest

Every test works in a temporary directory; no real library or history is used.
"""

import io
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from rich.console import Console

import main_CLI
from tests.fake_vndb import RELEASES, VNS, FakeVndb
from vnrename import naming, renamer, ui, vndb
from vnrename.naming import NameLayout, NameParts, parse_folder
from vnrename.renamer import History, PlannedRename, RenameError


def tree(base):
    """Every path below base with its content, to prove nothing got lost."""
    return {str(p.relative_to(base)): p.read_text(encoding="utf-8") if p.is_file() else None for p in Path(base).rglob("*")}


class TempCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name) / "library"
        self.base.mkdir()
        self.history = History(str(Path(temp.name) / "state" / "history.jsonl"))

    def folder(self, name, *files):
        (self.base / name).mkdir()
        for file in files or ("game.dat",):
            (self.base / name / file).write_text(f"{name}/{file}", encoding="utf-8")

    def item(self, old, new):
        return PlannedRename(str(self.base), old, new)

    def names(self):
        return sorted(os.listdir(self.base))


class ParsingTests(unittest.TestCase):
    def test_typical_download_name(self):
        p = parse_folder("[040428] [Key] CLANNAD (iso+mds) + Soundtrack")
        self.assertEqual((p.title, p.date, p.producer), ("CLANNAD", "040428", "Key"))
        self.assertEqual(p.leftovers, ["iso+mds", "Soundtrack"])

    def test_own_format_keeps_flags_and_tags(self):
        p = parse_folder("[Key][040428][L5] Clannad {18+, ♫} (Romance, Drama)")
        self.assertTrue(p.formatted)
        self.assertEqual((p.flags, p.tags, p.leftovers), (["18+", "♫"], ["Romance", "Drama"], []))

    def test_names_from_the_old_gui_keep_flags_and_tags(self):
        p = parse_folder("[Key] [040428] [L5] Clannad ★, ♫ (Romance)")
        self.assertEqual((p.formatted, p.title, p.flags, p.tags), (False, "Clannad", ["★", "♫"], ["Romance"]))

    def test_custom_layout(self):
        layout = NameLayout(("title", "date", "producer", "tags"))
        name = NameParts("Key", "040428", 5, "Clannad", ("18+",), ("Drama",)).build(layout)
        self.assertEqual(name, "Clannad [040428][Key] (Drama)")
        self.assertTrue(parse_folder(name, layout).formatted)
        self.assertFalse(parse_folder(name).formatted)
        self.assertEqual(parse_folder(name, layout).tags, ["Drama"])
        for bad in ((), ("date",), ("title", "title"), ("title", "x")):
            with self.assertRaises(ValueError):
                NameLayout(bad)

    def test_impossible_date_is_not_a_date(self):
        self.assertEqual(parse_folder("[040231] X").date, "")

    def test_long_date(self):
        self.assertEqual(parse_folder("[2004-04-28] X").date, "040428")

    def test_edition_marks_are_not_producers(self):
        for mark in ("18+", "English", "RJ123456", "v1.02", "Unknown Producer"):
            self.assertEqual(parse_folder(f"[{mark}] X").producer, "", mark)

    def test_there_is_always_something_to_search_for(self):
        for name in ("[Key]", "+", "()", "[040428][Key CLANNAD]", "+Tic"):
            self.assertTrue(parse_folder(name).title or name == "()", name)

    def test_search_terms_get_shorter(self):
        self.assertEqual(naming.search_terms("Tomoyo_After ~Wonderful Life~ v1.02")[-1], "Tomoyo")
        self.assertNotIn("The", naming.search_terms("The House"))


class FlagTests(TempCase):
    def test_ost_must_be_a_word(self):
        for name in ("Lost Colors", "Ghost", "Hostel", "Frostbite", "Postcard"):
            self.assertFalse(naming.detect_ost("/nowhere", name), name)
        for name in ("Game + OST", "game_ost", "OST1", "Original Soundtrack"):
            self.assertTrue(naming.detect_ost("/nowhere", name), name)

    def flags(self, name, *files):
        self.folder(name, *files)
        return naming.merge_flags(parse_folder(name), str(self.base / name))

    def test_fandisc(self):
        self.assertEqual(self.flags("A {18+}", "Fan Disc.iso"), ["18+", "★"])
        self.assertEqual(self.flags("B + Fandisc"), ["★"])
        self.assertEqual(self.flags("C Fandisc"), [])        # this one is the fandisc
        self.assertEqual(self.flags("D {★}", "fandisc.iso"), ["★"])

    def test_notes_in_the_name_become_flags(self):
        for name, expected in (("A [English] (uncensored)", ["Uncensored", "EN"]), ("B (R18) [MTL]", ["18+", "MTL"]),
                               ("C (Kenneth) [Eng Patch]", ["EN"]), ("English Lessons", []), ("D (2018)", [])):
            with self.subTest(name=name):
                self.assertEqual(self.flags(name), expected)

    def adult(self, vn_id, name="Game", files=()):
        """True if 18+ is suggested for a folder with this name and these files."""
        self.folder(name)
        for file in files:
            path = self.base / name / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("")
        vn, parsed = next(v for v in VNS if v["id"] == vn_id), parse_folder(name)
        releases = vndb.sort_releases([r for r in RELEASES if r["vns"][0]["id"] == vn_id], vn, "", parsed.getchu)
        return "18+" in vndb.suggest_parts(parsed, str(self.base), vn, releases[0], releases).flags

    def test_adult_flag_needs_certainty(self):
        self.assertTrue(self.adult("v97", "A"))                                   # only exists as 18+
        self.assertFalse(self.adult("v4", "B"))                                   # never 18+
        self.assertFalse(self.adult("v33", "C"))                                  # exists both ways
        self.assertFalse(self.adult("v12", "D"))                                  # all ages, with a patch
        self.assertTrue(self.adult("v33", "[990604][20167][Key] Kanon"))          # the number names the 18+ edition

    def test_the_folder_knows_better_than_vndb(self):
        self.assertTrue(self.adult("v12", "A", ["game/TNLT_adult_patch.rpa"]))
        self.assertTrue(self.adult("v12", "B", ["Tomoyo/data/adultsonly.xp3"]))
        self.assertTrue(self.adult("v12", "C (18+ patch)"))
        self.assertFalse(self.adult("v97", "D [All Ages]"))
        self.assertFalse(self.adult("v12", "E", ["patch.xp3", "a/b/c/d/adult.xp3"]))    # says nothing, too deep

    def test_adult_patch_names(self):
        for name in ("adult.xp3", "adultsonly.xp3", "TNLT_adult_patch.rpa", "nekopara_vol4_Steam_R18DLC", "R18 Patch.exe",
                     "18+ patch", "Patch_18+.zip", "AdultPatch.zip", "18禁パッチ.exe", "nsfw.rpa"):
            self.assertTrue(naming.is_adult_patch(name), name)
        for name in ("patch.xp3", "adulthood patch.zip", "How to get the 18+ patch.txt", "18+ patch.url", "adult.png",
                     "all ages patch R18.exe", "no adult patch.rpa", "patch 2018.zip", "patch r180.exe", "young adult.dat",
                     "remove_r18_patch.exe"):
            self.assertFalse(naming.is_adult_patch(name), name)

    def test_search_for_patches_is_limited(self):
        self.folder("A", *(f"{n}.dat" for n in range(50)))
        self.assertEqual(len(naming._files_below(str(self.base), limit=20)), 20)
        self.assertEqual(naming._files_below(str(self.base / "missing")), [])

    def test_another_release_changes_only_producer_and_date(self):
        vn, (first, second) = VNS[5], [r for r in RELEASES if r["vns"][0]["id"] == "v33"]
        parsed = parse_folder("Kanon")
        parts = replace(vndb.suggest_parts(parsed, str(self.base), vn, first), flags=("18+",), title="Mine")
        self.assertEqual(vndb.with_release(parts, parsed, vn, second), replace(parts, date="000107"))

    def test_getchu_number_in_the_name(self):
        p = parse_folder("[210625][1125261][SMEE] Title (OST)")
        self.assertEqual((p.getchu, p.producer, p.date, p.leftovers), ("1125261", "SMEE", "210625", ["OST"]))
        self.assertEqual(parse_folder("[SMEE][210625][G1125261] A").getchu, "1125261")
        self.assertEqual(parse_folder("[1106940] A").getchu, "")                  # no date: could be anything
        for name in ("[210625][2021][SMEE] A", "[210625][20210625] A", "[210625][RJ123456] A"):
            self.assertEqual(parse_folder(name).getchu, "", name)
        # Also if the number looks like a date, and without anything in front of it.
        name = NameParts("SMEE", "Unknown", None, "A", getchu="040428").build()
        self.assertEqual(name, "[SMEE][Unknown] A [G040428]")
        p = parse_folder(name)
        self.assertEqual((p.formatted, p.date, p.getchu, p.title, p.leftovers), (True, "", "040428", "A", []))
        self.assertTrue(parse_folder("[Key][040428][L5] Clannad {EN}").formatted)  # names without one stay finished

    def test_long_getchu_label_of_version_2_4_0(self):
        p = parse_folder("[Key][040428][L5] Clannad {EN} (Drama) [Getchu-36101]")
        self.assertEqual((p.getchu, p.flags, p.tags, p.leftovers), ("36101", ["EN"], ["Drama"], []))
        self.assertFalse(p.formatted)                                             # so the short form is offered

    def test_getchu_number_without_its_part_is_reported(self):
        short = NameLayout(("producer", "date", "title"))
        parsed = parse_folder("[210625][1125261][SMEE] A")
        self.assertEqual(naming.dropped_notes(parsed, (), short), ["Getchu 1125261"])
        self.assertEqual(naming.dropped_notes(parsed, ()), [])

    def test_optional_parts_next_to_each_other(self):
        layout = NameLayout(("producer", "date", "length", "title", "getchu", "vndb"))
        self.assertTrue(layout.matches("[Key][040428] Clannad [VNDB-v4]"))
        self.assertTrue(layout.matches("[Key][040428][L5] Clannad [G36101][VNDB-v4]"))
        self.assertFalse(layout.matches("[Key][040428][L5]Clannad [VNDB-v4]"))

    def test_only_lost_notes_are_reported(self):
        parsed = parse_folder("A [English Patch] (iso+mds) + Soundtrack")
        self.assertEqual(naming.dropped_notes(parsed, ("EN", "♫")), ["iso+mds"])
        self.assertEqual(naming.dropped_notes(parsed, ()), ["English Patch", "iso+mds", "Soundtrack"])
        self.assertEqual(naming.dropped_notes(parse_folder("A [English v2]"), ("EN",)), ["English v2"])

    def test_vndb_id_in_the_name(self):
        layout = naming.NameLayout((*naming.STANDARD_PARTS, "vndb"))
        parts = NameParts("Key", "040428", 5, "Clannad", ("18+",), vn_id="v4")
        name = parts.build(layout)
        self.assertEqual(name, "[Key][040428][L5] Clannad {18+} [VNDB-v4]")
        self.assertEqual(parts.build(), "[Key][040428][L5] Clannad {18+}")
        self.assertTrue(layout.matches(name))
        self.assertFalse(layout.matches(parts.build()))   # so existing folders are offered again
        for known in (layout, naming.DEFAULT_LAYOUT):
            p = parse_folder(name, known)
            self.assertEqual((p.vn_id, p.title, p.leftovers), ("v4", "Clannad", []))
        self.assertEqual(parse_folder("Clannad [v4]").vn_id, "")  # a version number

    def test_retired_flag_is_left_out_visibly(self):
        p = parse_folder("[Key][040428][L5] Clannad {18+, ☆}")
        self.assertEqual((p.flags, p.leftovers), (["18+"], ["☆"]))
        self.assertEqual(parse_folder("[Key] [040428] [L5] Clannad ☆").flags, [])
        self.assertEqual(parse_folder("Lucky☆Star").title, "Lucky☆Star")


class NameTests(unittest.TestCase):
    def test_forbidden_characters(self):
        self.assertEqual(naming.sanitize('Fate/stay: "A"?*<b>|\\'), "Fate-stay - 'A'b--")
        self.assertEqual(naming.sanitize("a\x1b[31m\u202eb\nc"), "a[31mb c")

    def test_built_names_are_always_valid(self):
        nasty = ["../../etc", "a/b", "C:\\x", "...", "", "名" * 300, "x" * 400, "\0", "CON", "t. "]
        for text in nasty:
            name = NameParts(text[:80], "bad", None, text).build()
            self.assertEqual(naming.name_problem(name), "", repr(text))
            self.assertLessEqual(len(name.encode()), 255)

    def test_second_run_gives_the_same_name(self):
        first = NameParts("Key", "040428", 5, "Title (Remake)", ("18+",), ("Drama",)).build()
        p = parse_folder(first)
        again = NameParts("Key", "040428", 5, "Title (Remake)", tuple(p.flags), tuple(p.tags))
        self.assertEqual(again.without_repeated_tags().build(), first)

    def test_unusable_names_are_refused(self):
        for name in ("", ".", "..", "a/b", "a:b", "a.", " a", "NUL", "x" * 256):
            self.assertTrue(naming.name_problem(name), repr(name))


class RenameTests(TempCase):
    def test_existing_folder_is_never_replaced(self):
        self.folder("A")
        for name, make in (("Empty", lambda p: p.mkdir()), ("File", lambda p: p.write_text("keep"))):
            make(self.base / name)
            before = tree(self.base)
            with self.assertRaises(RenameError):
                renamer.rename_folder(self.item("A", name))
            self.assertEqual(tree(self.base), before)

    def test_vanished_or_swapped_folder(self):
        self.folder("A")
        item = self.item("A", "B")
        (self.base / "A").rename(self.base / "moved")
        with self.assertRaises(RenameError):
            renamer.rename_folder(item)
        self.folder("A")
        with self.assertRaises(RenameError):
            renamer.rename_folder(item)
        self.assertEqual(self.names(), ["A", "moved"])

    def test_target_outside_the_library(self):
        self.folder("A")
        for new in ("../B", "sub/B", str(self.base.parent / "B")):
            with self.assertRaises(RenameError):
                renamer.rename_folder(self.item("A", new))
        self.assertEqual(self.names(), ["A"])

    def test_case_only_change(self):
        self.folder("clannad")
        self.assertEqual(renamer.plan_problem(str(self.base), "clannad", "CLANNAD", []), "")
        try:
            renamer.rename_folder(self.item("clannad", "CLANNAD"))
        except RenameError:
            self.assertEqual(self.names(), ["clannad"])      # refused, and it says so
        else:
            self.assertEqual(self.names(), ["CLANNAD"])

    def test_plan_conflicts(self):
        self.folder("A"), self.folder("B"), self.folder("Taken")
        planned = [self.item("A", "New")]
        self.assertIn("plan", renamer.plan_problem(str(self.base), "B", "NEW", planned))
        self.assertIn("exists", renamer.plan_problem(str(self.base), "B", "taken", planned))

    def test_undo_restores_everything(self):
        self.folder("A"), self.folder("B")
        before, session = tree(self.base), self.history.new_session()
        self.history.rename(session, self.item("A", "X"))
        self.history.rename(session, self.item("B", "Y"))
        self.assertEqual(self.names(), ["X", "Y"])
        (undo,) = self.history.sessions()
        for item in undo.items:
            self.history.undo(undo.id, item)
        self.assertEqual(tree(self.base), before)
        self.assertEqual(self.history.sessions(), [])

    def test_undo_does_not_overwrite(self):
        self.folder("A")
        self.history.rename("s", self.item("A", "X"))
        self.folder("A")
        before = tree(self.base)
        with self.assertRaises(RenameError):
            self.history.undo("s", self.item("A", "X"))
        self.assertEqual(tree(self.base), before)

    def test_crash_right_after_a_rename_can_be_undone(self):
        self.folder("A")
        item = self.item("A", "X")
        self.history._write("s", item, "started")
        self.assertEqual(self.history.sessions(), [])        # not renamed yet
        renamer.rename_folder(item)
        with open(self.history.path, "a") as file:
            file.write('{"session": "s", "ti')               # half a line
        self.assertEqual(len(self.history.sessions()), 1)

    def test_no_history_means_no_rename(self):
        self.folder("A")
        blocked = self.base.parent / "file"
        blocked.write_text("")
        with self.assertRaises(RenameError):
            History(str(blocked / "history.jsonl")).rename("s", self.item("A", "X"))
        self.assertEqual(self.names(), ["A"])

    def test_scan_skips_files_links_and_hidden_folders(self):
        self.folder("b"), self.folder("A"), self.folder(".git"), self.folder("$RECYCLE.BIN")
        (self.base / "file.txt").write_text("")
        try:
            (self.base / "link").symlink_to(self.base / "A", target_is_directory=True)
        except OSError:
            pass                                             # Windows without developer mode
        self.assertEqual(renamer.list_folders(str(self.base)), ["A", "b"])

    def test_shortcut_never_replaces_a_file(self):
        self.folder("A")
        renamer.add_shortcut(str(self.base / "A"), "v4")
        link = self.base / "A" / renamer.SHORTCUT_NAME
        self.assertIn("https://vndb.org/v4", link.read_text())
        link.write_text("mine")
        renamer.add_shortcut(str(self.base / "A"), "v5")
        self.assertEqual(link.read_text(), "mine")

    def test_dangerous_locations(self):
        self.assertTrue(renamer.folder_problem(str(self.base / "missing")))
        self.assertEqual(renamer.folder_problem(str(self.base)), "")
        if os.name != "nt":
            self.assertTrue(renamer.folder_problem("/"))
            self.assertTrue(renamer.folder_problem("/etc"))
        (self.base / "Game.EXE").write_text("")
        self.assertIn("inside of a game", renamer.folder_warning(str(self.base)))


class VndbTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeVndb().__enter__()
        self.addCleanup(self.fake.__exit__)
        patch = mock.patch.object(vndb, "API_URL", self.fake.url)
        patch.start()
        self.addCleanup(patch.stop)
        self.client = vndb.VndbClient()
        self.client._closing.wait = lambda seconds: False    # retry without the pause
        self.addCleanup(self.client.close)

    def test_original_title_and_exact_date_give_full_marks(self):
        result = self.client.find(parse_folder("[Nitroplus][031226] 沙耶の唄"))
        self.assertEqual((result.candidates[0].id, result.candidates[0].score), ("v97", 1.0))

    def test_shortened_search(self):
        self.assertEqual(self.client.find(parse_folder("Kanon ~Standard Edition~")).query, "Kanon")

    def test_getchu_number(self):
        find = lambda name: self.client.find(parse_folder(name))
        found = find("[080101][502245][X] Kanon")
        self.assertEqual((found.query, [(c.id, c.score) for c in found.candidates]), ("Getchu 502245", [("v4", 1.0)]))
        found = find("[100101][640000][Key] Tomoyo After")                        # a collection
        self.assertEqual([c.id for c in found.candidates], ["v12", "v4"])
        self.assertGreater(found.candidates[0].score, 0.8)
        self.assertEqual(find("[990604][7777777][Key] Kanon").query, "Kanon")     # unknown to VNDB
        self.assertEqual(self.client.search("getchu 20167", parse_folder("x")).candidates[0].id, "v33")
        self.assertEqual(self.client.search("G20167", parse_folder("x")).candidates[0].id, "v33")
        # The number beats the date in the name.
        self.assertEqual(self.client.releases(VNS[0], "040428", "502245")[0]["id"], "r3")

    def test_missing_subtitle_is_likely_but_not_certain(self):
        score = vndb.score(VNS[1], "tomoyo after")
        self.assertTrue(0.8 < score < main_CLI.CONFIDENT, score)

    def test_later_edition_does_not_favor_a_spin_off(self):
        main = {"id": "v5", "title": "Little Busters!", "released": "2007-07-27"}
        spin_off = {"id": "v6", "title": "Little Busters! SS", "released": "2012-10-29"}
        first, second = (vndb.score(vn, "Little Busters", "121026") for vn in (main, spin_off))
        self.assertGreater(first, second + main_CLI.CLEAR_LEAD)

    def test_edition_in_the_folder_name(self):
        self.assertGreater(vndb.score(VNS[5], "Kanon ~Standard Edition~"), 0.8)

    def test_all_release_pages_are_read(self):
        pages = [[{"id": f"r{i}", "released": "2004-04-28"} for i in range(100)],
                 [{"id": "last", "released": "2012-10-26"}]]
        with mock.patch.object(self.client, "_post", side_effect=pages):
            self.assertEqual(self.client.releases(VNS[0], "121026")[0]["id"], "last")

    def test_vndb_id(self):
        found = self.client.search("https://vndb.org/v11", parse_folder("x")).candidates
        self.assertEqual([c.id for c in found], ["v11"])

    def test_outage_is_not_no_results(self):
        parsed = parse_folder("Kanon")
        self.fake.failures = [500] * vndb.ATTEMPTS
        with self.assertRaises(vndb.VndbError):
            self.client.find(parsed)
        self.assertEqual(self.client.find(parsed).candidates[0].id, "v33")    # retry works

    def test_short_outage_is_retried(self):
        self.fake.failures = [429, 503]
        self.assertTrue(self.client.find(parse_folder("Kanon")).candidates)

    def test_release_order(self):
        def first(date=""):
            return vndb.sort_releases(RELEASES[:4], VNS[0], date)[0]["id"]
        self.assertEqual(first(), "r2")                      # not the trial or the patch
        self.assertEqual(first("080229"), "r3")              # the edition named by the folder

    def test_producer_does_not_depend_on_the_order(self):
        vn = {"id": "v1", "title": "X", "developers": [{"name": "Nitro Plus"}, {"name": "MAGES."}]}
        names = [{"name": n, "developer": True} for n in ("MAGES.", "Nitro Plus")]
        for order in (names, names[::-1]):
            self.assertEqual(vndb.parts_from(vn, {"producers": order}).producer, "Nitro Plus")
            self.assertEqual(vndb.parts_from(vn, {"producers": order}, "Mages").producer, "MAGES.")

    def test_missing_data(self):
        parts = vndb.parts_from({"id": "v1", "title": "X", "developers": [], "length": None}, None)
        self.assertEqual(parts.build(), "[Unknown Producer][Unknown] X")


class ConversationTests(TempCase):
    """The whole program, from typed answers to folders on disk."""

    def run_cli(self, answers, *arguments, fake=None):
        answers = iter(answers)

        def typed(prompt=""):
            try:
                return next(answers)
            except StopIteration:
                raise EOFError
        output = io.StringIO()
        console = Console(file=output, width=100, highlight=False, markup=False, emoji=False)
        with FakeVndb() as server:
            server.failures = fake or []
            with mock.patch.object(vndb, "API_URL", server.url), \
                 mock.patch.object(main_CLI, "History", lambda: self.history), \
                 mock.patch.object(vndb, "ATTEMPTS", 1), \
                 mock.patch("builtins.input", typed), \
                 mock.patch.object(ui, "console", console):
                code = main_CLI.main(list(arguments) or [str(self.base)])
        self.assertEqual(list(answers), [], "not every answer was used")
        return code, output.getvalue()

    def test_rename_and_undo(self):
        self.folder("CLANNAD"), self.folder("[TYPE-MOON] Fate stay night {18+}")
        before = tree(self.base)
        self.run_cli(["1", "y", "1", "y", "yes"])
        self.assertEqual(self.names(), ["[Key][040428][L5] Clannad",
                                        "[TYPE-MOON][040130][L5] Fate-stay night {18+}"])
        self.run_cli(["y"], "--undo")
        self.assertEqual(tree(self.base), before)

    def test_nothing_happens_without_the_final_yes(self):
        self.folder("CLANNAD")
        before = tree(self.base)
        endings = (["c"], ["", "y", "ye", "c"], [], ["1"])
        for ending in endings:
            self.run_cli(["1", "y", *ending])
            self.assertEqual(tree(self.base), before, ending)
        self.run_cli(["1", "y"], str(self.base), "--dry-run")
        self.assertEqual(tree(self.base), before)
        self.assertFalse(os.path.exists(self.history.path))

    def test_ctrl_c_changes_nothing(self):
        self.folder("CLANNAD")
        with mock.patch.object(main_CLI, "choose_candidate", side_effect=KeyboardInterrupt):
            self.assertEqual(self.run_cli([])[0], 130)
        self.assertEqual(self.names(), ["CLANNAD"])

    def test_wrong_numbers_select_nothing(self):
        self.folder("CLANNAD")
        _, output = self.run_cli(["-1", "0", "9", "1.5", "²", "one", "s"])
        self.assertEqual(output.count("Nothing was selected"), 6)
        self.assertNotIn("New name", output)
        self.assertEqual(self.names(), ["CLANNAD"])

    def test_picking_an_unrelated_title_gives_a_warning(self):
        self.folder("Kanon")
        _, output = self.run_cli(["f", "Saya no Uta", "1", "c", "f", "v33", "1", "s"])
        self.assertEqual(output.count("does not look like"), 1)

    def test_unknown_title_can_be_skipped(self):
        self.folder("Qwertz")
        self.run_cli([""])
        self.assertEqual(self.names(), ["Qwertz"])

    def test_two_folders_cannot_get_the_same_name(self):
        self.folder("CLANNAD"), self.folder("Clannad copy")
        self.run_cli(["1", "y", "1", "y", "s", "yes"])
        self.assertEqual(self.names(), ["Clannad copy", "[Key][040428][L5] Clannad"])

    def test_back_edit_and_release(self):
        self.folder("CLANNAD"), self.folder("Kanon")
        self.run_cli(["1", "y", "b",                         # back drops CLANNAD from the plan
                      "1", "r", "2", "e", "", "bad", "", "Title: 2", "18+", "Drama", "y",
                      "s", "yes"])
        self.assertEqual(self.names(), ["Kanon", "[Key][080229][L5] Title - 2 {18+} (Drama)"])

    def test_getchu_number_finds_the_exact_release(self):
        self.folder("[080229][502245][Key] nobody finds this title")
        _, output = self.run_cli(["1", "y", "yes"])
        self.assertIn("Results for Getchu 502245", output)
        self.assertEqual(self.names(), ["[Key][080229][L5] Clannad [G502245]"])

    def test_outage_then_retry(self):
        self.folder("Kanon")
        self.run_cli(["r", "1", "y", "yes"], fake=[500])
        self.assertEqual(self.names(), ["[Key][990604][L4] Kanon"])

    def test_one_failure_does_not_stop_the_rest(self):
        self.folder("CLANNAD"), self.folder("Kanon")
        real = os.rename

        def locked(source, target):
            if source.endswith("CLANNAD"):
                raise PermissionError(13, "in use")
            real(source, target)
        with mock.patch("os.rename", locked):
            code, output = self.run_cli(["1", "y", "1", "y", "yes"])
        self.assertEqual(code, 1)
        self.assertIn("Access denied", output)
        self.assertEqual(self.names(), ["CLANNAD", "[Key][990604][L4] Kanon"])

    def test_markup_and_escape_codes_in_names_are_harmless(self):
        # Windows does not allow the escape character in names.
        name = "[bold red] Kanon" + ("" if os.name == "nt" else "\x1b[2J")
        self.folder(name)
        _, output = self.run_cli(["s"])
        self.assertIn("[bold red]", output)
        self.assertNotIn("\x1b[2J", output)


if __name__ == "__main__":
    unittest.main()
