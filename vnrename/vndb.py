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
    UNKNOWN_DATE, UNKNOWN_PRODUCER, NameParts, ParsedFolder, format_date, merge_flags, search_terms,
)

API_URL = "https://api.vndb.org/kana"
TIMEOUT = 10
ATTEMPTS = 3
MAX_CANDIDATES = 5
PAGE_SIZE = 100          # the most VNDB sends at once
MAX_RELEASE_PAGES = 5

VN_FIELDS = "id,title,alttitle,titles.title,aliases,released,developers.name,olang,length"
RELEASE_FIELDS = ("id,title,released,official,patch,languages.lang,vns.id,vns.rtype,"
                  "producers.name,producers.developer,languages.mtl,platforms,minage,has_ero,uncensored,voiced,"
                  "extlinks.name,extlinks.id")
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

def has_getchu(release: dict, number: str) -> bool:
    return any(link.get("name") == "getchu" and str(link.get("id")) == number for link in release.get("extlinks") or [])


def sort_releases(releases: list[dict], vn: dict, folder_date: str = "", getchu: str = "") -> list[dict]:
    """Best release first.

    The release with the folder's Getchu number is certain. Next, a release whose date is already in the folder name wins, because that is
    the edition the user owns. Otherwise: the earliest official, complete
    release in the original language, with trials and patches last.
    """
    def key(release: dict):
        rtype = next((v.get("rtype") for v in release.get("vns") or [] if v.get("id") == vn.get("id")), "complete")
        languages = [entry.get("lang") for entry in release.get("languages") or []]
        date = release.get("released") or ""
        return (
            not (getchu and has_getchu(release, getchu)),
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


def with_release(parts: NameParts, parsed: ParsedFolder, vn: dict, release: dict | None) -> NameParts:
    """The name after choosing another release. Everything else stays as edited."""
    facts = parts_from(vn, release, parsed.producer)
    return replace(parts, producer=facts.producer, date=facts.date)


_COMPUTERS = {"win", "lin", "mac", "dos", "p98"}         # an all-ages console port is no reason for doubt


def is_adult(release: dict) -> bool:
    return bool(release.get("has_ero")) or (release.get("minage") or 0) >= 18


def only_adult(vn: dict, releases: list[dict], getchu: str = "") -> bool:
    """True if VNDB leaves no doubt that the user's copy is 18+.

    VNDB rates releases, not visual novels. If a title also exists for computers
    without adult scenes, nothing tells which one the user has, unless a Getchu
    number names the exact release.
    """
    exact = [r for r in releases if getchu and has_getchu(r, getchu)]
    if exact:
        return is_adult(exact[0])

    def types(release: dict) -> dict:
        return {v.get("id"): v.get("rtype") for v in release.get("vns") or []}

    games = [r for r in releases if r.get("official", True) and not r.get("patch")
             and types(r).get(vn.get("id")) in ("complete", "partial")]
    # Cut editions on Steam often have no age rating, or count as "partial".
    cut = any(not is_adult(r) and len(types(r)) == 1 and _COMPUTERS.intersection(r.get("platforms") or [])
              for r in games)
    return not cut and any(is_adult(r) for r in games)


def suggest_parts(parsed: ParsedFolder, base: str, vn: dict, release: dict | None,
                  releases: list[dict] | None = None) -> NameParts:
    """The suggested new name: VNDB's facts plus the folder's own flags and tags."""
    path = os.path.join(base, parsed.name)
    flags = merge_flags(parsed, path, (release or {}).get("title") or "", only_adult(vn, releases or [], parsed.getchu))
    parts = replace(parts_from(vn, release, parsed.producer), flags=tuple(flags), tags=tuple(parsed.tags),
                    getchu=parsed.getchu)
    return parts.without_repeated_tags()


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
        if number := re.fullmatch(r"(?:getchu[\s-]*|g)(\d{5,7})", query.strip(), re.IGNORECASE):
            return self._search_getchu(number[1], parsed)
        found = self._post("vn", {
            "filters": ["search", "=", query], "fields": self._fields,
            "sort": "searchrank", "results": 25,
        })
        scored = [Candidate(vn, score(vn, query, parsed.date, parsed.producer)) for vn in found]
        return sorted(scored, key=lambda c: c.score, reverse=True)[:self._limit]

    def _search_getchu(self, number: str, parsed: ParsedFolder) -> list[Candidate]:
        """The visual novels in the release that the shop getchu.com sells under this number."""
        releases = self._post("release", {"filters": ["extlink", "=", ["getchu", number]], "fields": "vns.id"})
        ids = sorted({v["id"] for r in releases for v in r.get("vns") or []})
        if not ids:
            return []
        same = [["id", "=", i] for i in ids]
        found = self._post("vn", {"filters": same[0] if len(same) == 1 else ["or", *same], "fields": self._fields,
                                  "results": PAGE_SIZE})
        if len(found) == 1:
            return [Candidate(found[0], 1.0)]
        # A collection: the folder's title tells which part of it is meant.
        scored = [Candidate(vn, max(score(vn, title, parsed.date, parsed.producer)
                                    for title in search_terms(parsed.title) or [""])) for vn in found]
        return sorted(scored, key=lambda c: c.score, reverse=True)

    def _find(self, parsed: ParsedFolder) -> SearchResult:
        if parsed.vn_id and (exact := self._search(parsed.vn_id, parsed)):
            return SearchResult(parsed.vn_id, exact)
        if parsed.getchu and (exact := self._search_getchu(parsed.getchu, parsed)):
            return SearchResult(f"Getchu {parsed.getchu}", exact)
        for query in search_terms(parsed.title):
            candidates = self._search(query, parsed)
            if candidates:
                return SearchResult(query, candidates)
        return SearchResult(parsed.title, [])

    def _search_result(self, query: str, parsed: ParsedFolder) -> SearchResult:
        return SearchResult(query, self._search(query, parsed))

    def _releases(self, vn: dict, folder_date: str, getchu: str) -> list[dict]:
        found: list[dict] = []
        for page in range(1, MAX_RELEASE_PAGES + 1):
            batch = self._post("release", {
                "filters": ["vn", "=", ["id", "=", vn["id"]]], "fields": RELEASE_FIELDS,
                "sort": "released", "results": PAGE_SIZE, "page": page,
            })
            found += batch
            if len(batch) < PAGE_SIZE:
                break
        return sort_releases(found, vn, folder_date, getchu)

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

    def submit_releases(self, vn: dict, folder_date: str = "", getchu: str = "") -> Future:
        return self._pool.submit(self._releases, vn, folder_date, getchu)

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

    def releases(self, vn: dict, folder_date: str = "", getchu: str = "") -> list[dict]:
        return self._wait(self.submit_releases(vn, folder_date, getchu))

    def close(self) -> None:
        self._closing.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
