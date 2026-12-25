"""Everything that is printed to, or read from, the terminal."""

from __future__ import annotations

import sys
import unicodedata

from rich.box import ROUNDED, SIMPLE_HEAD
from rich.console import Console, Group
from rich.padding import Padding
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from . import __version__
from .naming import NameParts, ParsedFolder, format_date
from .renamer import PlannedRename, Session
from .vndb import SearchResult

try:
    import readline  # noqa: F401  (gives input() arrow keys on Linux and macOS)
except ImportError:
    pass             # Windows consoles have line editing built in

# Only the 16 standard colours, so the user's own terminal theme is respected.
PART_STYLES = {
    "producer": "cyan", "date": "green", "length": "blue",
    "title": "bold", "flags": "yellow", "tags": "magenta",
}
LENGTHS = {1: "Very short", 2: "Short", 3: "Medium", 4: "Long", 5: "Very long"}

# Folder names are full of [brackets], which rich would read as markup, so
# markup is off everywhere and styles are only applied through Text objects.
console = Console(highlight=False, markup=False, emoji=False)


def prepare_output() -> None:
    """Never crash on a symbol the terminal or a redirected file can't show."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            utf8 = {} if stream.isatty() else {"encoding": "utf-8"}
            stream.reconfigure(errors="replace", **utf8)


def clean(text: object) -> str:
    """Hide control characters, so a name can't send commands to the terminal."""
    return "".join("\ufffd" if unicodedata.category(c) in ("Cc", "Cs") else c for c in str(text))


# ---------------------------------------------------------------- messages

def _line(symbol: str, style: str, message: str) -> None:
    grid = Table.grid(padding=(0, 1))
    grid.add_row(Text(symbol, style=f"bold {style}"), Text(clean(message)))
    console.print(Padding(grid, (0, 0, 0, 2)))


def info(message: str) -> None:
    _line("•", "cyan", message)


def success(message: str) -> None:
    _line("✓", "green", message)


def warn(message: str) -> None:
    _line("!", "yellow", message)


def error(message: str) -> None:
    _line("✗", "red", message)


def busy(message: str):
    """A spinner to show while waiting."""
    return console.status(Text(message, style="dim"), spinner="dots", spinner_style="cyan")


# ----------------------------------------------------------------- prompts

def ask(*choices: tuple[str, str], label: str = "") -> str:
    """Show the available keys, then read one answer."""
    hint = Text()
    if label:
        hint.append(clean(label), style="bold")
        hint.append("   " if choices else "")
    for i, (key, meaning) in enumerate(choices):
        hint.append("   " if i else "")
        hint.append(key, style="bold cyan")
        # Non-breaking spaces keep a key and its meaning on the same line.
        hint.append(f" {meaning}".replace(" ", "\u00a0"), style="dim")
    console.print()
    console.print(Padding(hint, (0, 0, 0, 2)))
    return input("  › ").strip()


def confirm(question: str) -> bool:
    """A yes/no question where only an explicit yes counts as yes."""
    while True:
        answer = ask(("y", "yes"), ("n", "no (Enter)"), label=question).lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("", "n", "no"):
            return False
        error("Please type y or n.")


# ----------------------------------------------------------------- screens

def header(dry_run: bool) -> None:
    title = Text.assemble(("VNRename", "bold cyan"), (f"  {__version__}", "dim"))
    lines = [title, Text("Tidy visual novel folder names with data from VNDB")]
    if dry_run:
        lines.append(Text("Preview mode: nothing will be renamed", style="bold yellow"))
    else:
        lines.append(Text("Nothing is renamed until you confirm the full list at the end", style="dim"))
    console.print()
    console.print(Panel(Group(*lines), box=ROUNDED, border_style="cyan", padding=(0, 2), expand=False))


def _bar(fraction: float, width: int, style: str) -> Text:
    filled = round(max(0.0, min(1.0, fraction)) * width)
    return Text.assemble(("━" * filled, style), ("─" * (width - filled), "dim"))


def folder_intro(parsed: ParsedFolder, position: int, total: int, queued: int) -> None:
    progress = Text.assemble(
        (f"Folder {position} of {total}  ", "bold"), _bar(position / total, 20, "cyan"),
        (f"  {queued} in plan", "green" if queued else "dim"),
    )
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="dim", no_wrap=True)
    grid.add_column(overflow="fold")
    grid.add_row("Folder", Text(clean(parsed.name), style="bold"))
    grid.add_row("Title", clean(parsed.title))
    for label, value in (("Date", parsed.date), ("Producer", parsed.producer),
                         ("Flags", ", ".join(parsed.flags)), ("Tags", ", ".join(parsed.tags))):
        if value:
            grid.add_row(label, clean(value))
    console.print()
    console.print(Panel(grid, title=progress, title_align="left", box=ROUNDED,
                        border_style="dim", padding=(0, 2)))


def _score_style(score: float) -> str:
    return "green" if score >= 0.85 else "yellow" if score >= 0.6 else "red"


def candidates(result: SearchResult) -> None:
    table = Table(box=SIMPLE_HEAD, header_style="dim", border_style="dim", pad_edge=False)
    table.add_column("#", style="bold cyan", justify="right")
    table.add_column("Title", overflow="fold", ratio=1)
    table.add_column("Developer", overflow="fold", max_width=22)
    table.add_column("Released", no_wrap=True)
    table.add_column("Match", no_wrap=True)
    for number, candidate in enumerate(result.candidates, start=1):
        title = Text(clean(candidate.title), style="bold")
        original = candidate.vn.get("alttitle")
        if original and original != candidate.title:
            title.append(f"\n{clean(original)}", style="not bold dim")
        style = _score_style(candidate.score)
        match = _bar(candidate.score, 8, style)
        match.append(f" {candidate.score:>4.0%}", style=style)
        match.append(f"\n{candidate.id}", style=f"dim link https://vndb.org/{candidate.id}")
        table.add_row(str(number), title, clean(candidate.developer or "Unknown"),
                      candidate.vn.get("released") or "Unknown", match)
    console.print(Padding(Text.assemble(("Results for ", "dim"), clean(result.query)), (1, 0, 0, 2)))
    console.print(Padding(table, (0, 0, 0, 1)))


def releases(items: list[dict], chosen: dict | None) -> None:
    table = Table(box=SIMPLE_HEAD, header_style="dim", border_style="dim", pad_edge=False)
    table.add_column("#", style="bold cyan", justify="right")
    table.add_column("Release", overflow="fold", ratio=1)
    table.add_column("Released", no_wrap=True)
    table.add_column("Language", no_wrap=True)
    table.add_column("Notes")
    for number, release in enumerate(items, start=1):
        types = {v.get("rtype") for v in release.get("vns") or []} - {"complete", None}
        notes = sorted(types) + ["patch"] * bool(release.get("patch"))
        if not release.get("official", True):
            notes.append("unofficial")
        if release is chosen:
            notes.insert(0, "current")
        languages = ", ".join(entry.get("lang", "?") for entry in release.get("languages") or [])
        table.add_row(str(number), clean(release.get("title") or "Untitled"),
                      release.get("released") or "Unknown", languages, ", ".join(notes))
    console.print(Padding(table, (0, 0, 0, 1)))


def coloured_name(parts: NameParts) -> Text:
    return Text.assemble(*((text, PART_STYLES[kind]) for kind, text in parts.segments()))


def preview(parsed: ParsedFolder, parts: NameParts, vn: dict, release: dict | None,
            problem: str, warnings: list[str]) -> None:
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="dim", no_wrap=True)
    grid.add_column(overflow="fold")
    grid.add_row("Now", clean(parsed.name))
    grid.add_row("New", coloured_name(parts))
    grid.add_row("", "")
    if release:
        date = release.get("released") or "no date"
        source = f"{release.get('title') or 'Untitled'} ({date})"
        if format_date(release.get("released")) != parts.date:
            source += ", date set separately"
        grid.add_row("Release", clean(source))
    if vn.get("length"):
        grid.add_row("Length", f"L{vn['length']} = {LENGTHS.get(vn['length'], 'Unknown')}")
    if parsed.leftovers:
        grid.add_row("Left out", Text(clean(", ".join(parsed.leftovers)), style="yellow"))
    console.print()
    console.print(Panel(grid, title=Text("New name", style="bold"), title_align="left", box=ROUNDED,
                        border_style="red" if problem else "green", padding=(0, 2)))
    for message in warnings:
        warn(message)
    if problem:
        error(problem)


def plan(items: list[PlannedRename], title: str, reverse: bool = False) -> None:
    """The full list of changes. ``reverse`` shows them as an undo."""
    table = Table(box=ROUNDED, border_style="cyan", show_lines=True, expand=True,
                  title=Text(title, style="bold"), title_justify="left", header_style="dim")
    table.add_column("#", style="bold cyan", justify="right")
    table.add_column("Now", overflow="fold", ratio=1)
    table.add_column("After", overflow="fold", ratio=1, style="green")
    for number, item in enumerate(items, start=1):
        before, after = (item.new, item.old) if reverse else (item.old, item.new)
        table.add_row(str(number), clean(before), clean(after))
    console.print()
    console.print(table)


def summary(done: int, failed: int, verb: str) -> None:
    text = Text(f"{done} {verb}", style="bold green" if done else "bold")
    if failed:
        text.append(f"   {failed} left unchanged", style="bold red")
    console.print()
    console.print(Panel(text, box=ROUNDED, border_style="red" if failed else "green",
                        padding=(0, 2), expand=False))


def history(sessions: list[Session], path: str) -> None:
    if not sessions:
        info("No renames to show yet.")
        return
    for session in reversed(sessions):                   # newest ends up nearest the prompt
        when = session.time.replace("T", " ")
        plan(session.items, f"{when}   {session.items[0].base}", reverse=True)
    info("“After” is the name an undo would restore. The newest session is last.")
    info(f"Stored in {path}")
