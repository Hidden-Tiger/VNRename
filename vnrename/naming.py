"""Reading old folder names and composing new ones.

Everything here is pure text work, apart from the helpers that look for a
soundtrack, fandisc or adult patch, which only list file names. Nothing in this module changes the disk.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import datetime

UNKNOWN_PRODUCER = "Unknown Producer"
UNKNOWN_DATE = "Unknown"

FANDISC = "★"  # a fandisc is included in the folder
OST = "♫"      # the soundtrack is included in the folder
ADULT, ENGLISH, MACHINE, UNCENSORED, IMAGE = "18+", "EN", "MTL", "Uncensored", "ISO"
# Versions before 2.1 used this for "there is a fandisc, but it is not here".
# That says something about the collection, not the folder, and went out of date.
RETIRED_FLAG = "☆"

# Most file systems stop at 255 bytes or 255 characters. Counting UTF-8 bytes
# is the stricter of the two, so a name that fits here fits everywhere.
MAX_NAME_BYTES = 255

# "[Key] [040428] [L5] Clannad ♫ (Drama)": written by versions before 2.0 of the
# GUI. These need a new name, but their flags and tags are the user's own.
_OLD_GUI = re.compile(r"^\[[^\[\]]+\] \[(?:\d{6}|Unknown)\] (?:\[L\d\])? *\S")
_OLD_GUI_FLAGS = re.compile(r"(?:\s+[★☆♫],?)+$")

# Bracketed text that describes an edition or a store code, never a producer.
_NOT_A_PRODUCER = re.compile(
    r"^(?:\d+\+?|r-?18|v\d[\d.]*|(?:rj|vj|bj)\d+|en|eng|english|jp|jpn|japanese|"
    r"cn|chinese|uncensored|censored|decensored|all[ -]?ages?|全年齢版?|unknown|unknown producer)$",
    re.IGNORECASE,
)

# Characters Windows forbids in names. Also applied on Linux and macOS, so a
# library stays usable when it is copied to a Windows disk or a NAS.
_REPLACEMENTS = {
    ":": " - ", "/": "-", "\\": "-", "|": "-", '"': "'",
    "?": "", "*": "", "<": "", ">": "",
}
_RESERVED = re.compile(r"^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$", re.IGNORECASE)

# "ost" must stand alone: a plain substring test also matches Lost, Ghost, Host.
_OST = re.compile(r"(?<![a-z])ost(?![a-z])|soundtrack|サウンドトラック|♫", re.IGNORECASE)
_FANDISC = re.compile(r"fan[ _-]?dis[ck]|ファンディスク", re.IGNORECASE)

# Notes such as "[English]" or "(uncensored)" in an old name, and the flag they
# mean. Only notes count, never the title: "English" may be part of that.
_NOTES = {
    ADULT: re.compile(r"(?<!\d)18\s*\+|(?<![a-z])r-?18(?!\d)|18禁", re.IGNORECASE),
    UNCENSORED: re.compile(r"(?<![a-z])(?:uncensored|decensored|uncen)(?![a-z])|無修正", re.IGNORECASE),
    ENGLISH: re.compile(r"(?<![a-z])(?:en|eng|english)(?![a-z])", re.IGNORECASE),
    MACHINE: re.compile(r"(?<![a-z])mtl(?![a-z])|machine[ -]?translat(?:ed|ion)", re.IGNORECASE),
}
_ALL_AGES = re.compile(r"(?<![a-z])all[ -]?ages?(?![a-z])|全年齢", re.IGNORECASE)

# Names that adult patches really have: "adultsonly.xp3", "adult.xp3", "TNLT_adult_patch.rpa",
# "nekopara_vol4_Steam_R18DLC". Many are just called "patch.xp3", which proves nothing.
_ADULT_WORD = r"(?:18\s*\+|r-?18|18禁|nsfw|adults?(?:[ _-]?only)?)"
_ADULT_PATCH = re.compile(rf"(?<![a-z0-9]){_ADULT_WORD}(?=[^a-z0-9]|patch|dlc)(?=.*(?:patch|パッチ|dlc))"
                          rf"|(?:patch|パッチ|dlc).*(?<![a-z0-9]){_ADULT_WORD}(?![a-z0-9])", re.IGNORECASE)
_ADULT_DATA = re.compile(rf"{_ADULT_WORD}\.(?:xp3|rpa|int|pak|arc|npa|ypf|dat|exe|zip|7z|rar)", re.IGNORECASE)
# "How to get the 18+ patch.txt", "All ages patch (no R18).exe"
_NO_PATCH = re.compile(r"\.(?:txt|url|html?|md|nfo|pdf|docx?|lnk|jpe?g|png|webp|bmp)$|all[ _-]?ages?|全年齢"
                       r"|(?<![a-z])(?:no|non|not|without|remove|removes|removal)(?![a-z])", re.IGNORECASE)
# Words that add nothing once the flag itself is in the name.
_FILLER = re.compile(r"(?<![a-z])(?:fan|patch|patched|translation|translated|version|ver|edition|included|with|and)"
                     r"(?![a-z])", re.IGNORECASE)


def _without_notes(text: str, flags) -> str:
    """What is left of a text once the notes these flags stand for are taken out."""
    for flag in flags:
        text = _FLAG_WORDS[flag].sub("", text)
    return text


def _says_nothing(rest: str) -> bool:
    return not re.search(r"\w", _FILLER.sub("", rest))


def _is_note(text: str) -> bool:
    """True for "English patch" or "Uncensored v1.2", which are not producers."""
    rest = _without_notes(text, _FLAG_WORDS)
    return rest != text and _says_nothing(re.sub(r"(?<!\w)v?\d[\d.]*(?!\w)", "", rest))


_FLAG_WORDS = {**_NOTES, OST: _OST, FANDISC: _FANDISC}

# "[VNDB-v4]" is an optional part. Plain "[v4]" would look like a version number.
_VN_ID = re.compile(r"\[VNDB-(v\d+)\]", re.IGNORECASE)
# The product number of the shop getchu.com. Many old names have it as "[210625][1125261][SMEE]".
# The new name has it as "[G1125261]", because a bare number can look like a date.
# Version 2.4.0 wrote "[Getchu-1125261]".
_GETCHU = re.compile(r"\[(?:G|Getchu-)(\d{5,7})\]")


# ------------------------------------------------------------------ layout

STANDARD_PARTS = ("producer", "date", "length", "title", "flags", "tags", "getchu")
PART_KINDS = (*STANDARD_PARTS, "vndb")                   # the last one only if the user adds it
_BRACKETED = ("producer", "date", "length", "vndb", "getchu")
_PART_PATTERNS = {
    "producer": r"\[[^\[\]]+\]", "date": r"\[(?:\d{6}|Unknown)\]", "length": r"\[L\d\]",
    "vndb": r"\[VNDB-v\d+\]", "getchu": r"\[G\d{5,7}\]", "title": r"\S.*?", "flags": r"\{[^{}]*\}", "tags": r"\([^()]*\)",
}


@dataclass(frozen=True)
class NameLayout:
    """Which parts a folder name has, and in which order. A title is required."""

    parts: tuple[str, ...] = STANDARD_PARTS

    def __post_init__(self) -> None:
        if "title" not in self.parts or len(set(self.parts)) != len(self.parts) or set(self.parts) - set(PART_KINDS):
            raise ValueError("A layout needs a title and may use each part only once.")

    def spacer(self, previous: str | None, kind: str) -> str:
        """Bracketed parts touch each other; everything else gets a space."""
        return "" if previous is None or (previous in _BRACKETED and kind in _BRACKETED) else " "

    def matches(self, name: str) -> bool:
        """True if the name already follows this layout."""
        required = [k for k in self.parts if k in ("producer", "date", "vndb")]
        if not required:
            return False                                 # any name would match
        required.append("title")
        pattern, before = "", {None}                     # what may stand directly before a part
        for kind in self.parts:
            spacers = {self.spacer(previous, kind) for previous in before}
            piece = (spacers.pop() if len(spacers) == 1 else " ?") + _PART_PATTERNS[kind]
            pattern += piece if kind in required else f"(?:{piece})?"
            before = {kind} if kind in required else before | {kind}
        return re.fullmatch(pattern, name) is not None


DEFAULT_LAYOUT = NameLayout()


# ---------------------------------------------------------------- old names

@dataclass
class ParsedFolder:
    """What could be learned from an existing folder name."""

    name: str
    title: str
    date: str = ""
    producer: str = ""
    flags: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    leftovers: list[str] = field(default_factory=list)  # text the new name will not contain
    formatted: bool = False
    vn_id: str = ""                                     # only from a name with "[VNDB-v4]"
    getchu: str = ""                                    # the shop's product number


def is_date(text: str) -> bool:
    """True for a real calendar date written as YYMMDD (so not 040231)."""
    if not re.fullmatch(r"[0-9]{6}", text):
        return False
    try:
        datetime.strptime(text, "%y%m%d")
    except ValueError:
        return False
    return True


def split_list(text: str) -> list[str]:
    """Split comma-separated text, dropping blanks and repeats."""
    items: list[str] = []
    for item in re.split(r"[,、]", text):
        item = item.strip()
        if item and item not in items:
            items.append(item)
    return items


def parse_folder(name: str, layout: NameLayout = DEFAULT_LAYOUT) -> ParsedFolder:
    short = _GETCHU.sub(r"[G\1]", name)
    formatted = layout.matches(name) and name == short
    old_gui = not formatted and bool(_OLD_GUI.match(name))
    ours = formatted or old_gui or layout.matches(short)
    parsed = ParsedFolder(name=name, title="", formatted=formatted)
    if found := _VN_ID.search(name):
        parsed.vn_id = found[1].lower()
    if found := _GETCHU.search(name):
        parsed.getchu = found[1]

    for segment in (s.strip() for s in re.findall(r"\[(.*?)\]", name)):
        compact = re.sub(r"[-./]", "", segment)
        if re.fullmatch(r"[0-9]{8}", compact) and is_date(compact[2:]):
            compact = compact[2:]                      # 2004-04-28 -> 040428
        if not parsed.date and is_date(compact):
            parsed.date = compact
        elif not segment or re.fullmatch(r"L\d|VNDB-v\d+", segment, re.IGNORECASE) or _GETCHU.fullmatch(
                f"[{segment}]") or segment.lower().startswith("unknown"):
            continue
        elif not parsed.producer and len(segment) >= 2 and not (
                _NOT_A_PRODUCER.match(segment) or _is_note(segment)):
            parsed.producer = segment
        else:
            parsed.leftovers.append(segment)
    if parsed.date and not parsed.getchu:                # next to a date, a bare number is a Getchu number
        parsed.getchu = next((s for s in parsed.leftovers if re.fullmatch(r"[0-9]{5,7}", s)), "")
        if parsed.getchu:
            parsed.leftovers.remove(parsed.getchu)

    for group in re.findall(r"\{(.*?)\}", name):
        parsed.flags += [f for f in split_list(group) if f not in parsed.flags]

    # In a name this tool wrote, (...) holds the user's tags. In any other name
    # it is usually noise such as "(iso+mds)", so it is reported, not kept.
    for group in re.findall(r"\((.*?)\)", name):
        if ours:
            parsed.tags += [t for t in split_list(group) if t not in parsed.tags]
        elif group.strip():
            parsed.leftovers.append(group.strip())

    title = re.sub(r"\[.*?\]|\(.*?\)|\{.*?\}", " ", name)
    title = " ".join(title.split())
    if old_gui and (symbols := _OLD_GUI_FLAGS.search(title)):
        parsed.flags += [s for s in re.findall("[★☆♫]", symbols[0]) if s not in parsed.flags]
        title = title[: symbols.start()]
    if RETIRED_FLAG in parsed.flags:
        parsed.flags.remove(RETIRED_FLAG)
        parsed.leftovers.append(RETIRED_FLAG)
    if "+" in title and not ours:
        head, _, tail = title.partition("+")           # "Title + Soundtrack"
        if head.strip():
            title = head.strip()
            if tail.strip():
                parsed.leftovers.append(tail.strip())
    # A name made only of brackets still needs something to search for.
    parsed.title = title or " ".join(re.sub(r"[\[\](){}]", " ", name).split())
    return parsed


def search_terms(title: str) -> list[str]:
    """Search terms to try in order, from the full title to a short form."""
    clean = " ".join(title.replace("_", " ").split())
    no_version = re.sub(r"\s*\b(?:v|ver\.?\s*)?\d+(?:\.\d+)+\b.*$", "", clean, flags=re.IGNORECASE)
    main_part = re.split(r"\s*[~～:：]\s*|\s+[-–—]\s*", no_version, maxsplit=1)[0]
    words = main_part.split()
    terms = [clean, no_version, main_part, " ".join(words[: max(1, len(words) // 2)])]
    result: list[str] = []
    for term in terms:
        term = term.strip()
        too_vague = term.lower() in {"a", "an", "the", "my", "no"}
        if term and not too_vague and term not in result:
            result.append(term)
    return result


# ------------------------------------------------------------------ flags

def _file_names(path: str) -> list[str]:
    try:
        return os.listdir(path)
    except OSError:
        return []


def detect_ost(path: str, folder_name: str, release_title: str = "") -> bool:
    return any(_OST.search(text) for text in (folder_name, release_title, *_file_names(path)))


def detect_fandisc(path: str, leftovers: list[str]) -> bool:
    """True if a fandisc is part of the folder.

    Evidence is a file or subfolder with that name, or an addition to the title
    such as "Title + Fandisc". The title itself doesn't count: a folder called
    "Title Fandisc" is the fandisc.
    """
    return any(_FANDISC.search(text) for text in (*leftovers, *_file_names(path)))


def _files_below(path: str, depth: int = 3, limit: int = 4000) -> list[str]:
    """Names of files and folders in the first levels. Limited, because network drives are slow."""
    names, level = [], [path]
    for _ in range(depth):
        below: list[str] = []
        for folder in level:
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        names.append(entry.name)
                        if entry.is_dir(follow_symlinks=False):
                            below.append(entry.path)
                        if len(names) >= limit:
                            return names
            except OSError:
                continue
        level = below
    return names


def is_adult_patch(name: str) -> bool:
    """True only if a file name leaves no doubt."""
    return not _NO_PATCH.search(name) and bool(_ADULT_DATA.fullmatch(name) or _ADULT_PATCH.search(name))


def adult_evidence(parsed: ParsedFolder, path: str) -> bool | None:
    """What the folder itself says about 18+ content. None if it says nothing."""
    if ADULT in parsed.flags or any(_NOTES[ADULT].search(text) for text in parsed.leftovers):
        return True
    if any(map(is_adult_patch, _files_below(path))):
        return True
    return False if any(_ALL_AGES.search(text) for text in parsed.leftovers) else None


def merge_flags(parsed: ParsedFolder, path: str, release_title: str = "", adult_title: bool = False) -> list[str]:
    """Keep the folder's own flags and add the ones detected automatically.

    ``adult_title`` says that VNDB leaves no doubt about 18+. The folder itself
    is the better witness, so this only counts if the folder is silent.
    """
    flags = list(parsed.flags)
    evidence = adult_evidence(parsed, path)
    adult = adult_title if evidence is None else evidence
    for flag, pattern in _NOTES.items():
        found = adult if flag == ADULT else any(pattern.search(text) for text in parsed.leftovers)
        if found and flag not in flags:
            flags.append(flag)
    if FANDISC not in flags and detect_fandisc(path, parsed.leftovers):
        flags.append(FANDISC)
    if OST not in flags and detect_ost(path, parsed.name, release_title):
        flags.append(OST)
    return flags


def dropped_notes(parsed: ParsedFolder, flags: tuple[str, ...], layout: NameLayout = DEFAULT_LAYOUT) -> list[str]:
    """Text from the old name that the new one loses, not counting what became a flag."""
    lost = [f"Getchu {parsed.getchu}"] if parsed.getchu and "getchu" not in layout.parts else []
    for text in parsed.leftovers:
        rest = _without_notes(text, [f for f in flags if f in _FLAG_WORDS])
        if rest == text or not _says_nothing(rest):
            lost.append(text)
    return lost


# -------------------------------------------------------------- new names

def format_date(value: str | None) -> str:
    """YYYY-MM-DD -> YYMMDD. Partial dates and "TBA" become "Unknown"."""
    try:
        return datetime.strptime(value or "", "%Y-%m-%d").strftime("%y%m%d")
    except ValueError:
        return UNKNOWN_DATE


def sanitize(text: str) -> str:
    """Make text safe to use inside a folder name on any system."""
    text = unicodedata.normalize("NFC", text)
    # Cc: control characters. Cf: invisible marks. Cs: broken half-characters.
    text = "".join(" " if c in "\t\r\n" else c for c in text
                   if c in "\t\r\n" or unicodedata.category(c) not in ("Cc", "Cf", "Cs"))
    for bad, good in _REPLACEMENTS.items():
        text = text.replace(bad, good)
    return " ".join(text.split())


@dataclass(frozen=True)
class NameParts:
    """The pieces of a name, by default ``[Producer][YYMMDD][L3] Title {Flags} (Tags)``."""

    producer: str
    date: str
    length: int | None
    title: str
    flags: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    vn_id: str = ""
    getchu: str = ""

    def _segments(self, title: str, layout: NameLayout) -> list[tuple[str, str]]:
        # Brackets inside a field would be misread the next time the name is parsed.
        def plain(text: str, brackets: str) -> str:
            return sanitize(re.sub(f"[{re.escape(brackets)}]", "", text))

        flags = ", ".join(filter(None, (plain(f, "{}") for f in self.flags)))
        tags = ", ".join(filter(None, (plain(t, "()") for t in self.tags)))
        texts = {
            "producer": f"[{plain(self.producer, '[]') or UNKNOWN_PRODUCER}]",
            "date": f"[{self.date if is_date(self.date) else UNKNOWN_DATE}]",
            "length": f"[L{self.length}]" if self.length else "",
            "vndb": f"[VNDB-{self.vn_id}]" if self.vn_id else "",
            "getchu": f"[G{self.getchu}]" if self.getchu else "",
            "title": title,
            "flags": f"{{{flags}}}" if flags else "",
            "tags": f"({tags})" if tags else "",
        }
        segments: list[tuple[str, str]] = []
        for kind in layout.parts:
            if texts[kind]:
                spacer = layout.spacer(segments[-1][0] if segments else None, kind)
                segments.append((kind, spacer + texts[kind]))
        return segments

    def segments(self, layout: NameLayout = DEFAULT_LAYOUT) -> list[tuple[str, str]]:
        """(kind, text) pairs, so the interface can color each part."""
        title = sanitize(self.title) or "Unknown Title"
        segments = self._segments(title, layout)
        # Windows silently strips trailing dots, so they must not end the name.
        if segments[-1][0] == "title":
            title = title.rstrip(". ") or "Unknown Title"
            segments = self._segments(title, layout)
        overflow = len("".join(t for _, t in segments).encode()) - MAX_NAME_BYTES
        if overflow > 0:
            keep = max(0, len(title.encode()) - overflow - len("…".encode()))
            title = title.encode()[:keep].decode(errors="ignore").rstrip() + "…"
            segments = self._segments(title, layout)
        return segments

    def build(self, layout: NameLayout = DEFAULT_LAYOUT) -> str:
        return "".join(text for _, text in self.segments(layout))

    def without_repeated_tags(self) -> "NameParts":
        """Drop tags that are really part of the title, e.g. "Title (Remake)"."""
        in_title = [t for group in re.findall(r"\((.*?)\)", sanitize(self.title)) for t in split_list(group)]
        return replace(self, tags=tuple(t for t in self.tags if t not in in_title))


def name_problem(name: str) -> str:
    """Explain why a name must not be used, or return "" if it is fine."""
    if not name or name in (".", ".."):
        return "The new name is empty."
    if name != os.path.basename(name) or any(c in _REPLACEMENTS or ord(c) < 32 for c in name):
        return "The new name contains characters that are not allowed in folder names."
    if name[-1] in " ." or name[0] == " ":
        return "The new name starts or ends with a space or a dot."
    if _RESERVED.match(name):
        return "Windows reserves this name."
    if len(name.encode()) > MAX_NAME_BYTES:
        return "The new name is too long. Shorten the flags, tags or producer."
    return ""
