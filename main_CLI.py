"""VNRename: rename visual novel folders using data from VNDB.

Run ``python main_CLI.py`` and follow the prompts, or see README.md.

This file holds the conversation with the user. The rest lives in vnrename/:
    naming.py    reads old folder names and composes new ones
    vndb.py      searches VNDB and ranks the results
    renamer.py   performs, records and undoes renames (nothing else touches the disk)
    ui.py        draws the interface
"""

from __future__ import annotations

import argparse
import os
import shlex
import sys
from dataclasses import dataclass, field, replace

try:
    from vnrename import __version__, ui
except ModuleNotFoundError as missing:
    if missing.name not in ("requests", "rich"):
        raise
    sys.exit(f"The package '{missing.name}' is not installed. Install what VNRename needs with:\n"
             f"    {sys.executable} -m pip install -r requirements-cli.txt")

from vnrename.naming import (
    UNKNOWN_DATE, NameParts, ParsedFolder, is_date, parse_folder, split_list,
)
from vnrename.renamer import (
    History, PlannedRename, RenameError, folder_problem, folder_warning, list_folders,
    long_path_warning, plan_problem,
)
from vnrename.vndb import Candidate, SearchResult, VndbClient, VndbError, parts_from, score, suggest_parts

# Enter accepts the first result only if it fits this well and beats the runner-up.
CONFIDENT, CLEAR_LEAD = 0.85, 0.05
MAX_RELEASES = 20


class Finish(Exception):
    """The user wants to stop reviewing and go to the final list."""


class Back(Exception):
    """The user wants to return to the previous folder."""


@dataclass
class Review:
    """State of one pass through a library."""

    base: str
    client: VndbClient
    planned: dict[str, PlannedRename] = field(default_factory=dict)  # keyed by old name


# ---------------------------------------------------- choosing the library

def clean_path(text: str) -> str:
    """Accept paths that are quoted, dragged into the terminal, or use ~."""
    text = text.strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    path = os.path.expanduser(text)
    if os.name != "nt" and "\\" in path and not os.path.isdir(path):
        try:
            unescaped = shlex.split(path)                # "My\ Games" from drag and drop
        except ValueError:
            unescaped = []
        if len(unescaped) == 1:
            path = unescaped[0]
    return os.path.abspath(path)


def usable_base(base: str) -> bool:
    problem = folder_problem(base)
    if problem:
        ui.error(problem)
        return False
    warning = folder_warning(base)
    if warning:
        ui.warn(warning)
        return ui.confirm("Use this folder anyway?")
    return True


def folders_to_review(base: str) -> list[ParsedFolder]:
    try:
        folders = [parse_folder(name) for name in list_folders(base)]
    except OSError as err:
        ui.error(f"The folder could not be read: {err.strerror}")
        return []
    if not folders:
        ui.warn("There are no folders in there.")
        return []
    ui.console.print()
    ui.success(f"Found {len(folders)} folder{'s' * (len(folders) != 1)} in {base}")
    formatted = sum(f.formatted for f in folders)
    if formatted:
        answer = ""
        while answer not in ("s", "a"):
            answer = ui.ask(("s", "skip them (Enter)"), ("a", "review all"),
                            label=f"{formatted} already follow{'s' * (formatted == 1)} the naming format.").lower() or "s"
        if answer == "s":
            folders = [f for f in folders if not f.formatted]
            if not folders:
                ui.success("Everything else is done. Nothing left to rename.")
    return folders


# ----------------------------------------------------- reviewing one folder

def new_search(parsed: ParsedFolder, client: VndbClient) -> SearchResult | None:
    """Ask for another search term. Returns None if the user changed their mind."""
    term = ui.ask(("Enter", "cancel"), label="Title, or a VNDB ID such as v4:")
    if not term:
        return None
    try:
        with ui.busy("Searching VNDB…"):
            return client.search(term, parsed)
    except VndbError as err:
        ui.error(str(err))
        return None


def first_search(parsed: ParsedFolder, client: VndbClient) -> SearchResult | None:
    """Search for a folder. Returns None to skip it."""
    while True:
        try:
            with ui.busy("Searching VNDB…"):
                return client.find(parsed)
        except VndbError as err:
            ui.error(str(err))
        while True:
            answer = ui.ask(("r", "retry (Enter)"), ("s", "skip"), ("q", "finish")).lower()
            if answer in ("", "r"):
                break
            if answer == "s":
                return None
            if answer == "q":
                raise Finish
            ui.error("That is not one of the options.")


def choose_candidate(parsed: ParsedFolder, client: VndbClient,
                     result: SearchResult) -> tuple[Candidate | None, SearchResult]:
    """Let the user pick a VN. The candidate is None if the folder is skipped."""
    show = True
    while True:
        found = result.candidates
        lead = found[0].score - found[1].score if len(found) > 1 else 1.0
        confident = bool(found) and found[0].score >= CONFIDENT and lead >= CLEAR_LEAD
        if show and found:
            ui.candidates(result)
        elif show:
            ui.console.print()
            ui.warn(f"VNDB has no results for “{result.query}”.")
        show = False

        choices = [("f", "find another title"), ("s", "skip" if confident else "skip (Enter)"),
                   ("b", "back"), ("q", "finish")]
        if found:
            numbers = "1" if len(found) == 1 else f"1-{len(found)}"
            choices.insert(0, (numbers, "choose (Enter = 1)" if confident else "choose"))
        answer = ui.ask(*choices).lower() or ("1" if confident else "s")

        if answer.isdecimal() and 1 <= int(answer) <= len(found):
            return found[int(answer) - 1], result
        if answer == "s":
            return None, result
        if answer == "b":
            raise Back
        if answer == "q":
            raise Finish
        if answer == "f":
            other = new_search(parsed, client)
            if other:
                result, show = other, True
        else:
            ui.error("That is not one of the options. Nothing was selected.")


def choose_release(releases: list[dict], current: dict | None) -> dict | None:
    if len(releases) > MAX_RELEASES:
        ui.info(f"Showing the {MAX_RELEASES} most relevant of {len(releases)} releases. "
                "For any other, use e to set the date yourself.")
        releases = releases[:MAX_RELEASES]
    ui.releases(releases, current)
    while True:
        answer = ui.ask((f"1-{len(releases)}", "choose"), ("Enter", "keep the current one"))
        if not answer:
            return current
        if answer.isdecimal() and 1 <= int(answer) <= len(releases):
            return releases[int(answer) - 1]
        ui.error("That is not one of the options.")


def edit_parts(parts: NameParts) -> NameParts:
    """Go through the parts of the name one by one."""
    ui.info("Press Enter to keep a value. For flags and tags, type - to clear them.")

    def edit(label: str, current: str) -> str:
        return ui.ask(label=f"{label}: {current or '(none)'}") or current

    producer = edit("Producer", parts.producer)
    while True:
        date = edit("Date (YYMMDD)", parts.date)
        if is_date(date) or date.lower() == UNKNOWN_DATE.lower():
            break
        ui.error("Use six digits such as 040428, or Unknown.")
    title = edit("Title", parts.title)
    flags = edit("Flags, separated by commas", ", ".join(parts.flags))
    tags = edit("Tags, separated by commas", ", ".join(parts.tags))
    return replace(
        parts, producer=producer, date=date, title=title,
        flags=() if flags == "-" else tuple(split_list(flags)),
        tags=() if tags == "-" else tuple(split_list(tags)),
    )


def review_name(parsed: ParsedFolder, review: Review, candidate: Candidate) -> bool:
    """Show the new name and let the user adjust it. False returns to the results."""
    vn = candidate.vn
    releases: list[dict] = []
    release_error = ""
    try:
        with ui.busy("Loading releases…"):
            releases = review.client.releases(vn, parsed.date)
    except VndbError as err:
        release_error = f"{err} The date and producer come from the VN entry instead."
    release = releases[0] if releases else None
    parts = suggest_parts(parsed, review.base, vn, release)
    show = True

    while True:
        new = parts.build()
        unchanged = new == parsed.name
        problem = "" if unchanged else plan_problem(
            review.base, parsed.name, new, list(review.planned.values()))
        if show:
            warnings = [release_error] if release_error else []
            # Compared with the folder, not with whatever the user searched for.
            if score(vn, parsed.title, parsed.date, parsed.producer) < 0.6:
                warnings.append(f"“{candidate.title}” does not look like this folder's name. "
                                "Check that it is really the same visual novel.")
            if parsed.date and parts.date != parsed.date:
                warnings.append(f"The folder said {parsed.date}, the new name says {parts.date}. "
                                "Use r to pick another release, or e to edit.")
            if os.name == "nt":
                warnings.append(long_path_warning(os.path.join(review.base, parsed.name), new))
            ui.preview(parsed, parts, vn, release, problem, [w for w in warnings if w])
            if unchanged:
                ui.success("This folder already has the right name.")
        show = False

        choices = [("e", "edit"), ("c", "other results"), ("s", "skip"), ("q", "finish without it")]
        if len(releases) > 1:
            choices.insert(1, ("r", "other release"))
        if unchanged:
            choices[-2:] = [("s", "next folder (Enter)"), ("q", "finish")]
        elif not problem:
            choices.insert(0, ("y", "add to plan (Enter)"))
        answer = ui.ask(*choices).lower() or ("s" if unchanged else "e" if problem else "y")

        if answer == "y" and not problem and not unchanged:
            review.planned[parsed.name] = PlannedRename(review.base, parsed.name, new)
            ui.success("Added to the plan.")
            return True
        if answer == "e":
            parts, show = edit_parts(parts), True
        elif answer == "r" and len(releases) > 1:
            chosen = choose_release(releases, release)
            if chosen is not release:
                # Producer and date belong to the release. Title, flags and tags stay as edited.
                facts = parts_from(vn, chosen, parsed.producer)
                parts = replace(parts, producer=facts.producer, date=facts.date)
                release = chosen
            show = True
        elif answer == "c":
            return False
        elif answer == "s":
            return True
        elif answer == "q":
            raise Finish
        else:
            ui.error("That is not one of the options.")


def review_folder(parsed: ParsedFolder, review: Review) -> None:
    result = first_search(parsed, review.client)
    while result:
        candidate, result = choose_candidate(parsed, review.client, result)
        if candidate is None or review_name(parsed, review, candidate):
            return


def review_library(base: str, folders: list[ParsedFolder]) -> list[PlannedRename]:
    """Go through all folders and return the renames the user agreed to."""
    client = VndbClient()
    review = Review(base, client)
    index = 0
    try:
        while index < len(folders):
            parsed = folders[index]
            review.planned.pop(parsed.name, None)        # decided again after "back"
            ui.folder_intro(parsed, index + 1, len(folders), len(review.planned))
            client.submit_find(parsed)
            if index + 1 < len(folders):
                client.submit_find(folders[index + 1])      # loads while the user decides
            try:
                review_folder(parsed, review)
                index += 1
            except Back:
                if index == 0:
                    ui.info("This is the first folder.")
                index = max(0, index - 1)
            except Finish:
                break
    finally:
        client.close()
    return list(review.planned.values())


# ------------------------------------------------------ applying and undoing

def confirm_plan(plan: list[PlannedRename]) -> list[PlannedRename]:
    """Show the complete list and return what the user confirms (maybe nothing)."""
    while plan:
        count = f"{len(plan)} folder{'s' * (len(plan) != 1)}"
        ui.plan(plan, f"Ready to rename {count}")
        while True:
            choices = [("yes", f"rename {count}"), ("c", "cancel")]
            if len(plan) > 1:
                choices.insert(1, ("1 2", "take numbers 1 and 2 off the list"))
            answer = ui.ask(*choices).lower()
            numbers = answer.replace(",", " ").split()
            if answer == "yes":
                return plan
            if answer == "c":
                return []
            if numbers and all(n.isdecimal() and 1 <= int(n) <= len(plan) for n in numbers):
                removed = {int(n) for n in numbers}
                plan = [item for i, item in enumerate(plan, start=1) if i not in removed]
                break
            ui.error("Type the whole word yes to rename, c to cancel, or numbers from the list.")
    return []


def run_each(items: list[PlannedRename], action, verb: str, reverse: bool = False) -> bool:
    """Apply an action to each item and report every result."""
    done = failed = 0
    ui.console.print()
    try:
        for item in items:
            before, after = (item.new, item.old) if reverse else (item.old, item.new)
            try:
                action(item)
            except (RenameError, OSError) as err:
                failed += 1
                ui.error(f"{before}\n{err}")
            else:
                done += 1
                ui.success(after)
    except KeyboardInterrupt:
        failed = len(items) - done
        ui.warn("Stopped early.")
    ui.summary(done, failed, verb)
    return failed == 0


def rename_library(base: str, history: History, dry_run: bool) -> bool:
    folders = folders_to_review(base)
    if not folders:
        return True
    plan = review_library(base, folders)
    if not plan:
        ui.console.print()
        ui.info("The plan is empty. Nothing was renamed.")
        return True
    if dry_run:
        ui.plan(plan, "Preview")
        ui.info("Preview mode: nothing was renamed.")
        return True
    plan = confirm_plan(plan)
    if not plan:
        ui.info("Cancelled. Nothing was renamed.")
        return True
    session = history.new_session()
    ok = run_each(plan, lambda item: history.rename(session, item), "renamed")
    ui.info("To bring the old names back, run: python main_CLI.py --undo")
    return ok


def undo_last(history: History) -> bool:
    sessions = history.sessions()
    if not sessions:
        ui.info("There is nothing to undo.")
        return True
    session = sessions[0]
    items = session.items[::-1]
    ui.plan(items, f"Undo the renames from {session.time.replace('T', ' ')}", reverse=True)
    if not ui.confirm("Bring back the old names?"):
        ui.info("Cancelled. Nothing was changed.")
        return True
    return run_each(items, lambda item: history.undo(session.id, item), "restored", reverse=True)


# -------------------------------------------------------------------- start

def interactive(history: History, dry_run: bool) -> None:
    """Ask what to do until the user quits (used when no folder is given)."""
    while True:
        answer = ui.ask(("u", "undo last session"), ("h", "history"), ("q", "quit"),
                        label="Folder that contains your visual novels:")
        command = answer.lower()
        if command == "q":
            return
        if command == "u":
            undo_last(history)
        elif command == "h":
            ui.history(history.sessions(), history.path)
        elif answer:
            base = clean_path(answer)
            if usable_base(base):
                rename_library(base, history, dry_run)


def parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="VNRename-CLI.exe" if getattr(sys, "frozen", False) else "main_CLI.py", description="Rename visual novel folders using data from VNDB. "
        "Nothing is renamed until you confirm the full list.")
    parser.add_argument("folder", nargs="?", help="folder that contains your visual novel folders "
                        "(you are asked for it if left out)")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("-n", "--dry-run", action="store_true", help="go through everything, rename nothing")
    action.add_argument("--undo", action="store_true", help="bring back the names from before the last session")
    action.add_argument("--history", action="store_true", help="list past renames that can be undone")
    parser.add_argument("--version", action="version", version=f"VNRename {__version__}")
    options = parser.parse_args(argv)
    if options.folder is not None and (options.undo or options.history):
        parser.error("--undo and --history do not take a folder")
    return options


def main(argv: list[str] | None = None) -> int:
    options = parse_arguments(argv)
    ui.prepare_output()
    history = History()
    try:
        if options.undo:
            return 0 if undo_last(history) else 1
        if options.history:
            ui.history(history.sessions(), history.path)
            return 0
        ui.header(options.dry_run)
        if options.folder is not None:
            base = clean_path(options.folder)
            return 0 if usable_base(base) and rename_library(base, history, options.dry_run) else 1
        interactive(history, options.dry_run)
        return 0
    except (KeyboardInterrupt, EOFError):
        # Renaming handles Ctrl+C itself, so getting here means nothing is half done.
        ui.console.print()
        ui.info("Stopped. No unconfirmed changes were made.")
        return 130


def opened_by_double_click() -> bool:
    """True if the .exe has a console window of its own, which closes with the program."""
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return False
    import ctypes
    # The .exe itself takes two processes; a shell would make it three.
    return ctypes.windll.kernel32.GetConsoleProcessList((ctypes.c_uint32 * 8)(), 8) <= 2


if __name__ == "__main__":
    code = main()
    if opened_by_double_click():
        try:
            input("\nPress Enter to close this window.")
        except (KeyboardInterrupt, EOFError):
            pass
    sys.exit(code)
