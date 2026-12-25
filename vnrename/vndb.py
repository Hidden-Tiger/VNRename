"""Talking to the VNDB "Kana" API: searching, scoring and picking releases."""

from __future__ import annotations

import difflib
import os
import re
import threading
import unicodedata
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, replace
from datetime import datetime

import requests

from .naming import (
    ADULT, UNKNOWN_DATE, UNKNOWN_PRODUCER, NameParts, ParsedFolder, adult_evidence, format_date, merge_flags,
    search_terms,
)

API_URL = "https://api.vndb.org/kana"
TIMEOUT = 10
ATTEMPTS = 3
MAX_CANDIDATES = 5
PAGE_SIZE = 100          # the most VNDB sends at once
MAX_RELEASE_PAGES = 5

VN_FIELDS = "id,title,alttitle,titles.title,aliases,released,developers.name,olang,length"
RELEASE_FIELDS = ("id,title,released,official,patch,languages.lang,vns.id,vns.rtype,"
                  "producers.name,producers.developer,languages.mtl,platforms,minage,has_ero,uncensored,voiced")
# Only loaded for a visual novel the user looks at more closely.
DETAIL_FIELDS = ("description,languages,platforms,length_minutes,votecount,devstatus,"
                 "tags.name,tags.rating,tags.spoiler,tags.category,"
                 "screenshots.url,screenshots.thumbnail,screenshots.sexual,screenshots.violence,"
                 "relations.id,relations.relation,relations.relation_official,relations.title")


class VndbError(Exception):
    """VNDB could not be reached or gave an unusable answer.

    Kept apart from "no results", so that an outage is never reported as
    "this visual novel does not exist".
    """


@dataclass
class Candidate:
    vn: dict
    score: float

    @property
    def id(self) -> str:
        return self.vn["id"]

    @property
    def title(self) -> str:
        return self.vn.get("title") or "Unknown Title"

    @property
    def developer(self) -> str:
        return ", ".join(_developers(self.vn))


@dataclass
class SearchResult:
    query: str
    candidates: list[Candidate]


# ----------------------------------------------------------------- scoring

def _normalize(text: str) -> str:
    """Ignore case, punctuation and full-width forms when comparing."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\W_]+", "", text) or text


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, _normalize(a), _normalize(b)).ratio()


def _main_title(title: str) -> str:
    return re.split(r"\s*[~～:：]\s*|\s+[-–—]\s*", title, maxsplit=1)[0] or title


def _title_similarity(query: str, title: str) -> float:
    """Like similarity(), but forgiving if only one side has a subtitle.

    Such a match stays just below what the interface accepts with a plain
    Enter, because sequels often share their main title.
    """
    partial = max(similarity(query, _main_title(title)), similarity(_main_title(query), title))
    return max(similarity(query, title), 0.84 * partial)


def _developers(vn: dict) -> list[str]:
    return [d["name"] for d in vn.get("developers") or [] if d.get("name")]


def _date_similarity(expected: str, released: str | None) -> float | None:
    """Compare the folder's date with the VN's first release.

    Returns None if the date says nothing: a folder that is newer than the
    first release may simply hold a later edition of the same VN.
    """
    actual = format_date(released)
    if actual == UNKNOWN_DATE:
        return None
    for digits, score in ((6, 1.0), (4, 0.8), (2, 0.5)):  # same day, month, year
        if expected[:digits] == actual[:digits]:
            return score
    later = datetime.strptime(expected, "%y%m%d") > datetime.strptime(actual, "%y%m%d")
    return None if later else 0.0


def score(vn: dict, query: str, date: str = "", producer: str = "") -> float:
    """How well a VN fits the folder, from 0 to 1.

    Only evidence the folder name really contains is counted. A folder that
    is just a title can therefore still reach 100%.
    """
    names = [vn.get("title"), vn.get("alttitle"), *(vn.get("aliases") or []),
             *(t.get("title") for t in vn.get("titles") or [])]
    title = max((_title_similarity(query, n) for n in names if n), default=0.0)
    evidence = [(0.6, title)]
    date_score = _date_similarity(date, vn.get("released")) if date else None
    if date_score is not None:
        evidence.append((0.2, date_score))
    if producer and _developers(vn):
        evidence.append((0.2, max(similarity(producer, d) for d in _developers(vn))))
    return sum(w * s for w, s in evidence) / sum(w for w, _ in evidence)


# ---------------------------------------------------------------- releases

def sort_releases(releases: list[dict], vn: dict, folder_date: str = "") -> list[dict]:
    """Best release first.

    A release whose date is already in the folder name wins, because that is
    the edition the user owns. Otherwise: the earliest official, complete
    release in the original language, with trials and patches last.
    """
    def key(release: dict):
        rtype = next((v.get("rtype") for v in release.get("vns") or [] if v.get("id") == vn.get("id")), "complete")
        languages = [entry.get("lang") for entry in release.get("languages") or []]
        date = release.get("released") or ""
        return (
            bool(release.get("patch")),
            rtype != "complete",
            not (folder_date and format_date(date) == folder_date),
            not release.get("official", True),
            bool(languages) and vn.get("olang") not in languages,
            format_date(date) == UNKNOWN_DATE,          # TBA or incomplete dates
            date,
        )
    return sorted(releases, key=key)


def _pick_producer(names: list[str], vn: dict, folder_producer: str) -> str:
    """Choose one of several co-developers, the same one every time.

    VNDB does not list a release's producers in a fixed order, so taking the
    first could give the same folder a different name on every run.
    """
    if folder_producer:
        best = max(sorted(names), key=lambda n: similarity(n, folder_producer))
        if similarity(best, folder_producer) >= 0.8:
            return best
    return next((d for d in _developers(vn) if d in names), min(names))


def parts_from(vn: dict, release: dict | None, folder_producer: str = "") -> NameParts:
    """Combine VN and release data into the pieces of the new name."""
    release = release or {}
    producers = [p for p in release.get("producers") or [] if p.get("name")]
    names = ([p["name"] for p in producers if p.get("developer")]
             or _developers(vn)
             or [p["name"] for p in producers])
    date = format_date(release.get("released"))
    if date == UNKNOWN_DATE:
        date = format_date(vn.get("released"))
    return NameParts(
        producer=_pick_producer(names, vn, folder_producer) if names else UNKNOWN_PRODUCER,
        date=date,
        length=vn.get("length"),
        title=vn.get("title") or "Unknown Title",
        vn_id=vn.get("id") or "",
    )


def suggest_parts(parsed: ParsedFolder, base: str, vn: dict, release: dict | None) -> NameParts:
    """The suggested new name: VNDB's facts plus the folder's own flags and tags."""
    path = os.path.join(base, parsed.name)
    flags = merge_flags(parsed, path, (release or {}).get("title") or "", is_adult(release))
    parts = replace(parts_from(vn, release, parsed.producer), flags=tuple(flags), tags=tuple(parsed.tags))
    return parts.without_repeated_tags()


# --------------------------------------------------------------------- 18+
#
# VNDB rates releases, not visual novels: one title can have an 18+ original,
# an all-ages edition on Steam and a patch that restores the cut scenes. So the
# flag follows the chosen release, unless the folder itself says more. Where a
# title exists both ways, ``adult_hint`` says so, and the user decides.

_COMPUTERS = {"win", "lin", "mac", "dos", "p98"}         # an all-ages console port is no reason for doubt


def is_adult(release: dict | None) -> bool:
    release = release or {}
    return bool(release.get("has_ero")) or (release.get("minage") or 0) >= 18


def follow_release(parts: NameParts, parsed: ParsedFolder, base: str, vn: dict,
                   before: dict | None, after: dict | None) -> NameParts:
    """The name after choosing another release.

    Producer and date belong to the release. So does 18+, unless the user has
    changed that flag. Title, tags and all other flags stay as edited.
    """
    facts = parts_from(vn, after, parsed.producer)
    flags = parts.flags
    untouched = (ADULT in flags) == is_adult(before)
    if untouched and adult_evidence(parsed, os.path.join(base, parsed.name)) is None:
        flags = (ADULT,) * is_adult(after) + tuple(f for f in flags if f != ADULT)
    return replace(parts, producer=facts.producer, date=facts.date, flags=flags)


def adult_hint(parts: NameParts, parsed: ParsedFolder, base: str, vn: dict,
               release: dict | None, releases: list[dict]) -> str:
    """Tell the user if VNDB can't settle the 18+ flag, or "" if there is no doubt."""
    on = is_adult(release)
    if (release is None or (ADULT in parts.flags) != on     # the user has decided
            or adult_evidence(parsed, os.path.join(base, parsed.name)) is not None):
        return ""
    # Trials don't count, nor do collections: their rating may be about another title in them.
    def types(entry: dict) -> list[tuple]:
        return [(v.get("id"), v.get("rtype")) for v in entry.get("vns") or []]

    own = [r for r in releases if _COMPUTERS.intersection(r.get("platforms") or [])]
    if on:
        # Cut editions on Steam often have no age rating, or count as "partial".
        mixed = any(r.get("official") and not r.get("patch") and not r.get("has_ero") and not is_adult(r)
                    and types(r) in ([(vn.get("id"), "complete")], [(vn.get("id"), "partial")]) for r in own)
        return "There is also a version without adult scenes. Turn 18+ off if that is yours." if mixed else ""
    adult = [r for r in own if r.get("has_ero") and types(r) == [(vn.get("id"), "complete")]]
    if not adult:
        return ""
    kind = "patch" if all(r.get("patch") for r in adult) else "version"
    return f"There is also an 18+ {kind}. Turn 18+ on if you have it."


# ------------------------------------------------------------------ client

class VndbClient:
    """Reads from VNDB on one background thread.

    The single thread lets the next folder load while the user is still
    deciding on the current one, and keeps requests polite and in order.
    """

    def __init__(self, limit: int = MAX_CANDIDATES, extra_fields: str = "") -> None:
        self._limit = limit
        self._fields = ",".join(filter(None, (VN_FIELDS, extra_fields)))
        self._session = requests.Session()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vndb")
        self._closing = threading.Event()
        self._folders: dict[str, Future] = {}
        self._known_details: dict[str, Future] = {}

    # -- requests

    def _post(self, endpoint: str, payload: dict) -> list[dict]:
        problem = ""
        for attempt in range(ATTEMPTS):
            wait = 1.5 * 2 ** attempt
            try:
                response = self._session.post(f"{API_URL}/{endpoint}", json=payload, timeout=TIMEOUT)
            except requests.Timeout:
                problem = "VNDB did not answer in time."
            except requests.ConnectionError:
                problem = "Could not connect to VNDB. Check your internet connection."
            except requests.RequestException as err:
                raise VndbError(f"The request to VNDB failed: {err}") from err
            else:
                if response.ok:
                    try:
                        results = response.json()["results"]
                    except (ValueError, KeyError, TypeError) as err:
                        raise VndbError("VNDB sent an answer that could not be read.") from err
                    return [r for r in results if isinstance(r, dict) and r.get("id")]
                if response.status_code == 429:
                    problem = "VNDB is limiting requests. Wait a minute, then retry."
                    if response.headers.get("Retry-After", "").isdigit():
                        wait = min(30, int(response.headers["Retry-After"]))
                elif response.status_code >= 500:
                    problem = f"VNDB has a server problem (HTTP {response.status_code})."
                else:
                    raise VndbError(f"VNDB refused the request (HTTP {response.status_code}).")
            if attempt + 1 < ATTEMPTS and self._closing.wait(wait):
                break
        raise VndbError(problem)

    def _search(self, query: str, parsed: ParsedFolder) -> list[Candidate]:
        vn_id = re.fullmatch(r"(?:https?://vndb\.org/)?(v\d+)/?", query.strip(), re.IGNORECASE)
        if vn_id:
            found = self._post("vn", {"filters": ["id", "=", vn_id[1].lower()], "fields": self._fields})
            return [Candidate(vn, 1.0) for vn in found]  # the user named it exactly
        found = self._post("vn", {
            "filters": ["search", "=", query], "fields": self._fields,
            "sort": "searchrank", "results": 25,
        })
        scored = [Candidate(vn, score(vn, query, parsed.date, parsed.producer)) for vn in found]
        return sorted(scored, key=lambda c: c.score, reverse=True)[:self._limit]

    def _find(self, parsed: ParsedFolder) -> SearchResult:
        if parsed.vn_id and (exact := self._search(parsed.vn_id, parsed)):
            return SearchResult(parsed.vn_id, exact)
        for query in search_terms(parsed.title):
            candidates = self._search(query, parsed)
            if candidates:
                return SearchResult(query, candidates)
        return SearchResult(parsed.title, [])

    def _search_result(self, query: str, parsed: ParsedFolder) -> SearchResult:
        return SearchResult(query, self._search(query, parsed))

    def _releases(self, vn: dict, folder_date: str) -> list[dict]:
        found: list[dict] = []
        for page in range(1, MAX_RELEASE_PAGES + 1):
            batch = self._post("release", {
                "filters": ["vn", "=", ["id", "=", vn["id"]]], "fields": RELEASE_FIELDS,
                "sort": "released", "results": PAGE_SIZE, "page": page,
            })
            found += batch
            if len(batch) < PAGE_SIZE:
                break
        return sort_releases(found, vn, folder_date)

    # -- without waiting (GUI)

    def submit_find(self, parsed: ParsedFolder) -> Future:
        """Look up a folder. Repeated calls share one lookup, unless it failed."""
        known = self._folders.get(parsed.name)
        if known is None or known.cancelled() or (known.done() and known.exception()):
            known = self._folders[parsed.name] = self._pool.submit(self._find, parsed)
        return known

    def submit_search(self, query: str, parsed: ParsedFolder) -> Future:
        return self._pool.submit(self._search_result, query, parsed)

    def _details(self, vn_id: str) -> dict:
        found = self._post("vn", {"filters": ["id", "=", vn_id], "fields": DETAIL_FIELDS})
        return found[0] if found else {}

    def submit_details(self, vn_id: str) -> Future:
        """Description, tags, screenshots and so on. Loaded once, unless it failed."""
        known = self._known_details.get(vn_id)
        if known is None or known.cancelled() or (known.done() and known.exception()):
            known = self._known_details[vn_id] = self._pool.submit(self._details, vn_id)
        return known

    def submit_releases(self, vn: dict, folder_date: str = "") -> Future:
        return self._pool.submit(self._releases, vn, folder_date)

    # -- with waiting (terminal)

    @staticmethod
    def _wait(future: Future):
        # Short waits, because Windows ignores Ctrl+C during one long wait.
        while True:
            try:
                return future.result(timeout=0.2)
            except FutureTimeout:
                if future.done():
                    return future.result()

    def find(self, parsed: ParsedFolder) -> SearchResult:
        """Candidates for a folder; instant if submit_find() already ran."""
        return self._wait(self.submit_find(parsed))

    def search(self, query: str, parsed: ParsedFolder) -> SearchResult:
        return self._wait(self.submit_search(query, parsed))

    def releases(self, vn: dict, folder_date: str = "") -> list[dict]:
        return self._wait(self.submit_releases(vn, folder_date))

    def close(self) -> None:
        self._closing.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
