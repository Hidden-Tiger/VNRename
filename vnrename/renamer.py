"""The only module that changes the disk.

Its operation on a library is ``os.rename`` of one folder within the same
parent. It never deletes, copies, merges or overwrites anything. On request,
the GUI also lets it add one new link file to a renamed folder.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from .naming import name_problem

_SKIPPED_NAMES = {"$recycle.bin", "system volume information", "lost+found", "@eadir", "#recycle"}
_GAME_FILES = (".exe", ".xp3", ".arc", ".dll", ".rpa")


class RenameError(Exception):
    """A rename was refused or failed. The folder still has its old name."""


# ---------------------------------------------------------------- scanning

def folder_problem(base: str) -> str:
    """Explain why a base directory must not be used, or return ""."""
    if not os.path.isdir(base):
        return "That folder does not exist."
    real = os.path.realpath(base)
    if os.name == "nt":
        protected = [os.environ.get(v, "") for v in
                     ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")]
        if os.path.isdir(os.path.join(real, "Windows", "System32")):
            return "That is the Windows system drive. Choose the folder that holds your visual novels."
    else:
        protected = ["/bin", "/boot", "/dev", "/etc", "/lib", "/proc", "/sbin", "/sys", "/usr", "/var",
                     "/System", "/Library", "/Applications"]
        if real == "/":
            return "That is the root of the system. Choose the folder that holds your visual novels."
    for path in filter(None, protected):
        path = os.path.normcase(os.path.realpath(path))
        if os.path.normcase(real) == path or os.path.normcase(real).startswith(path + os.sep):
            # macOS keeps per-user temporary folders below /private/var.
            if not real.startswith("/private/var/folders"):
                return "That is a system folder. Renaming things there could break your computer."
    return ""


def folder_warning(base: str) -> str:
    """Point out a base directory that is probably a mistake, or return ""."""
    if os.path.realpath(base) == os.path.realpath(os.path.expanduser("~")):
        return "This is your home folder. Folders such as Documents and Downloads would be listed."
    try:
        with os.scandir(base) as entries:
            if any(e.name.lower().endswith(_GAME_FILES) for e in entries):
                return ("This looks like the inside of a game, not a collection of games. "
                        "Renaming a game's own folders would break it.")
    except OSError:
        pass
    return ""


def list_folders(base: str) -> list[str]:
    """Names of the real folders in base, leaving out hidden, system and linked ones."""
    names = []
    with os.scandir(base) as entries:
        for entry in entries:
            is_junction = getattr(entry, "is_junction", lambda: False)  # Python 3.12+
            try:
                if (entry.name.startswith(".") or entry.name.lower() in _SKIPPED_NAMES
                        or is_junction() or not entry.is_dir(follow_symlinks=False)):
                    continue
            except OSError:
                continue
            names.append(entry.name)
    return sorted(names, key=str.casefold)


# ---------------------------------------------------------------- planning

@dataclass
class PlannedRename:
    base: str
    old: str
    new: str
    # Identifies the folder itself rather than its name, to notice if another
    # program swaps it between the review and the rename.
    identity: tuple[int, int] = field(default=(0, 0))

    def __post_init__(self) -> None:
        if self.identity == (0, 0):
            try:
                self.identity = _identity(self.old_path)
            except OSError:
                pass

    @property
    def old_path(self) -> str:
        return os.path.join(self.base, self.old)

    @property
    def new_path(self) -> str:
        return os.path.join(self.base, self.new)


def _identity(path: str) -> tuple[int, int]:
    info = os.lstat(path)
    return info.st_dev, info.st_ino


def plan_problem(base: str, old: str, new: str, planned: list[PlannedRename]) -> str:
    """Explain why old -> new must not be planned, or return ""."""
    problem = name_problem(new)
    if problem:
        return problem
    # Compare without case even on Linux: Windows and macOS treat these as equal.
    wanted = new.casefold()
    for item in planned:
        if item.old != old and item.new.casefold() == wanted:
            return f"Another folder in this plan already gets this name: {item.old}"
    try:
        taken = [n for n in os.listdir(base) if n != old and n.casefold() == wanted]
    except OSError as err:
        return f"The library folder could not be read: {err.strerror}"
    if taken:
        return "A file or folder with this name already exists. It will not be overwritten."
    return ""


def long_path_warning(old_path: str, new: str, limit: int = 259, max_files: int = 20000) -> str:
    """Warn if files inside would exceed the classic Windows path limit."""
    longest, seen = 0, 0
    for root, _, files in os.walk(old_path):
        for name in files:
            longest = max(longest, len(os.path.join(root, name)) - len(old_path))
            seen += 1
        if seen > max_files:
            break
    total = len(os.path.dirname(old_path)) + 1 + len(new) + longest
    if total > limit and len(new) > len(os.path.basename(old_path)):
        return f"Some files inside would get paths of {total} characters. Many Windows games fail above {limit}."
    return ""


# ---------------------------------------------------------------- renaming

def rename_folder(item: PlannedRename) -> None:
    """Rename one folder, re-checking everything first. Never overwrites."""
    problem = name_problem(item.new)
    if problem:
        raise RenameError(problem)
    _move(item.old_path, item.new_path, item.identity)


def _move(source: str, target: str, identity: tuple[int, int] = (0, 0)) -> None:
    if os.path.dirname(source) != os.path.dirname(target):
        raise RenameError("The folder would end up in a different place.")
    if os.path.islink(source) or not os.path.isdir(source):
        raise RenameError("The folder is no longer there.")
    if identity != (0, 0) and _identity(source) != identity:
        raise RenameError("A different folder now has this name.")
    # On Linux and macOS os.rename silently replaces an existing empty folder,
    # so this check matters. The one allowed case is the same folder under a
    # different capitalisation, on a disk that ignores case.
    if os.path.lexists(target) and _identity(target) != _identity(source):
        raise RenameError("The new name is already taken. Nothing was overwritten.")
    try:
        os.rename(source, target)
    except PermissionError as err:
        raise RenameError("Access denied. Close any game, player or window using the folder, then retry.") from err
    except OSError as err:
        raise RenameError(err.strerror or str(err)) from err
    # Some systems accept a change of capitals only, but keep the old spelling.
    if os.path.basename(target) not in os.listdir(os.path.dirname(target)):
        raise RenameError("The system reported success but kept the old name.")


SHORTCUT_NAME = "VN Shortcut.url"


def save_picture(path: str, data: bytes) -> None:
    """Save a cover or screenshot where the user chose to."""
    with open(path, "wb") as file:
        file.write(data)


def add_shortcut(folder: str, vn_id: str) -> None:
    """Put a link to the VNDB page into a folder. Keeps any file already there.

    Only used if the user turned it on in the GUI.
    """
    try:
        # Mode "x" creates a new file or fails; it can't replace one.
        with open(os.path.join(folder, SHORTCUT_NAME), "x", encoding="utf-8") as file:
            file.write(f"[InternetShortcut]\nURL=https://vndb.org/{vn_id}\n")
    except FileExistsError:
        pass
    except OSError as err:
        raise RenameError(f"The VNDB shortcut could not be created ({err.strerror}).") from err


# ----------------------------------------------------------------- history

@dataclass
class Session:
    id: str
    time: str
    items: list[PlannedRename]


def default_history_path() -> str:
    custom = os.environ.get("VNRENAME_STATE_DIR")
    if custom:
        folder = custom
    elif sys.platform == "win32":
        folder = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "VNRename")
    else:
        state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
        folder = os.path.join(state, "vnrename")
    return os.path.join(folder, "history.jsonl")


class History:
    """An append-only log of renames that makes undo possible.

    Each rename is written down *before* it happens and again afterwards, so
    a crash or power cut halfway through can still be undone.
    """

    def __init__(self, path: str | None = None) -> None:
        self.path = path or default_history_path()

    def _write(self, session: str, item: PlannedRename, status: str) -> None:
        line = json.dumps({
            "session": session, "time": datetime.now().isoformat(timespec="seconds"), "status": status,
            "base": item.base, "old": item.old, "new": item.new,
        })
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as file:
                file.write(line + "\n")
                file.flush()
                os.fsync(file.fileno())
        except OSError as err:
            raise RenameError(f"The undo history could not be written ({err.strerror}).") from err

    def new_session(self) -> str:
        return uuid.uuid4().hex[:12]

    def rename(self, session: str, item: PlannedRename) -> None:
        """Rename and record. Without a history entry there is no rename."""
        self._write(session, item, "started")
        try:
            rename_folder(item)
        except RenameError:
            self._write(session, item, "failed")
            raise
        try:
            self._write(session, item, "done")
        except RenameError:
            pass  # "started" is enough: sessions() checks the disk for these

    def undo(self, session: str, item: PlannedRename) -> None:
        _move(item.new_path, item.old_path)
        try:
            self._write(session, item, "undone")
        except RenameError:
            pass  # the folder is back; a stale entry only fails its checks later

    def sessions(self) -> list[Session]:
        """Sessions with renames that are still in effect, newest first."""
        try:
            with open(self.path, encoding="utf-8") as file:
                lines = file.readlines()
        except OSError:
            return []
        found: dict[str, dict[tuple[str, str, str], tuple[str, str]]] = {}
        for line in lines:
            try:
                e = json.loads(line)
                found.setdefault(e["session"], {})[(e["base"], e["old"], e["new"])] = (e["status"], e["time"])
            except (ValueError, KeyError, TypeError):
                continue  # a line cut short by a crash must not block the rest
        result = []
        for session, entries in found.items():
            items = [PlannedRename(*key) for key, (status, _) in entries.items()
                     if status == "done" or (status == "started" and self._took_effect(*key))]
            if items:
                result.append(Session(session, next(iter(entries.values()))[1], items))
        return result[::-1]

    @staticmethod
    def _took_effect(base: str, old: str, new: str) -> bool:
        return os.path.isdir(os.path.join(base, new)) and not os.path.lexists(os.path.join(base, old))
