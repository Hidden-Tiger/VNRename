"""Turns VNDB's codes and markup into words, for the details and the release line."""

from __future__ import annotations

import re

from .ui_text import LENGTHS

LANGUAGES = {
    "ar": "Arabic", "ca": "Catalan", "cs": "Czech", "da": "Danish", "de": "German", "el": "Greek", "en": "English",
    "eo": "Esperanto", "es": "Spanish", "fa": "Persian", "fi": "Finnish", "fr": "French", "he": "Hebrew",
    "hi": "Hindi", "hr": "Croatian", "hu": "Hungarian", "id": "Indonesian", "it": "Italian", "ja": "Japanese",
    "ko": "Korean", "lt": "Lithuanian", "lv": "Latvian", "ms": "Malay", "nl": "Dutch", "no": "Norwegian",
    "pl": "Polish", "pt-br": "Portuguese (Brazil)", "pt-pt": "Portuguese (Portugal)", "ro": "Romanian",
    "ru": "Russian", "sk": "Slovak", "sv": "Swedish", "ta": "Tagalog", "th": "Thai", "tr": "Turkish",
    "uk": "Ukrainian", "vi": "Vietnamese", "zh": "Chinese", "zh-Hans": "Chinese (simplified)",
    "zh-Hant": "Chinese (traditional)",
}
PLATFORMS = {
    "win": "Windows", "lin": "Linux", "mac": "macOS", "web": "Browser", "ios": "iOS", "and": "Android", "dos": "DOS",
    "dvd": "DVD player", "bdp": "Blu-ray player", "drc": "Dreamcast", "nds": "Nintendo DS", "n3d": "Nintendo 3DS",
    "swi": "Switch", "sw2": "Switch 2", "wii": "Wii", "wiu": "Wii U", "gba": "Game Boy Advance",
    "gbc": "Game Boy Color", "nes": "Famicom", "sfc": "Super Famicom", "p88": "PC-88", "p98": "PC-98",
    "pce": "PC Engine", "pcf": "PC-FX", "ps1": "PS1", "ps2": "PS2", "ps3": "PS3", "ps4": "PS4", "ps5": "PS5",
    "psp": "PSP", "psv": "PS Vita", "sat": "Saturn", "xb1": "Xbox", "xb3": "Xbox 360", "xbo": "Xbox One",
    "xxs": "Xbox X/S", "fmt": "FM Towns", "msx": "MSX", "tdo": "3DO", "vnd": "VNDS", "mob": "Other mobile",
    "oth": "Other",
}
VOICED = {1: "not voiced", 2: "only adult scenes voiced", 3: "partly voiced", 4: "fully voiced"}
RELATIONS = {"char": "Shares characters", "fan": "Fandisc", "orig": "Original game", "preq": "Prequel",
             "seq": "Sequel", "ser": "Same series", "set": "Same setting", "side": "Side story",
             "par": "Parent story", "alt": "Alternative version"}
STATUS = {1: "In development", 2: "Cancelled"}

# VNDB has thousands of tags, most of them very specific. These say what kind of
# story it is, so they come first and are the ones suggested for a folder name.
GENRES = (
    "Romance", "Drama", "Comedy", "Mystery", "Horror", "Psychological Horror", "Fantasy", "Urban Fantasy",
    "High Fantasy", "Dark Fantasy", "Science Fiction", "Suspense", "Thriller", "Slice of Life", "Action",
    "Adventure", "Detective Work", "Historical", "War", "Mecha", "Post Apocalyptic Earth", "Time Travel", "Tragedy",
    "Nakige", "Utsuge", "Nukige", "Kinetic Novel", "Otome Game", "Boy x Boy Romance", "Girl x Girl Romance",
)


def language(code: str) -> str:
    return LANGUAGES.get(code, code)


def length_text(vn: dict) -> str:
    """For example "Very long, about 78 hours"."""
    words = LENGTHS.get(vn.get("length"), "Unknown")
    minutes = vn.get("length_minutes")
    if not minutes:
        return words
    time = f"{round(minutes / 60)} hours" if minutes >= 90 else f"{minutes} minutes"
    return f"about {time}".capitalize() if words == "Unknown" else f"{words}, about {time}"


def release_text(release: dict | None) -> str:
    """One line about a release: language, platform, age rating, voices."""
    if not release:
        return ""
    words = [language(entry.get("lang") or "") + (" (machine translated)" if entry.get("mtl") else "")
             for entry in release.get("languages") or []]
    platforms = [PLATFORMS.get(p, p) for p in release.get("platforms") or []]
    words += platforms[:3] + ["more platforms"] * (len(platforms) > 3)
    age = release.get("minage")
    if release.get("has_ero"):
        words.append("adult scenes")
    elif age is not None:
        words.append(f"from age {age}" if age else "all ages")
    if release.get("uncensored"):
        words.append("uncensored")
    if release.get("voiced") in VOICED:
        words.append(VOICED[release["voiced"]])
    text = ", ".join(filter(None, words))
    return text[:1].upper() + text[1:]


def genres(details: dict) -> list[str]:
    """The visual novel's genres, clearest first, without spoilers."""
    found = [t for t in details.get("tags") or [] if t.get("name") in GENRES and not t.get("spoiler")
             and (t.get("rating") or 0) >= 1]
    return [t["name"] for t in sorted(found, key=lambda t: -t["rating"])]


def themes(details: dict, limit: int = 6) -> list[str]:
    """Other telling tags. Leaves out spoilers, sexual ones and descriptions of single characters."""
    found = [t for t in details.get("tags") or []
             if t.get("category") == "cont" and not t.get("spoiler") and (t.get("rating") or 0) >= 1.5
             and t.get("name") and t["name"] not in GENRES
             and not re.search(r"Protagonist|Heroine|Hero\b", t["name"])]
    return [t["name"] for t in sorted(found, key=lambda t: -t["rating"])][:limit]


def plain_description(text: str | None) -> str:
    """VNDB's description without its markup, and with spoilers taken out."""
    text = re.sub(r"\[spoiler\].*?(?:\[/spoiler\]|$)", "(spoiler left out)", text or "", flags=re.S | re.I)
    text = re.sub(r"\[/?(?:url(?:=[^\]]*)?|b|i|u|s|quote|raw|code)\]", "", text, flags=re.I)
    return re.sub(r"\n{3,}", "\n\n", text).strip()
