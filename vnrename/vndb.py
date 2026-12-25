"""Talking to the VNDB "Kana" API: searching, scoring and picking releases."""

from __future__ import annotations

import difflib
import re
import threading
import unicodedata
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass

import requests

from .naming import (
    UNKNOWN_DATE, UNKNOWN_PRODUCER, NameParts, ParsedFolder, format_date, search_terms,
)

API_URL = "https://api.vndb.org/kana"
TIMEOUT = 10
ATTEMPTS = 3
MAX_CANDIDATES = 5

VN_FIELDS = "id,title,alttitle,titles.title,aliases,released,developers.name,olang,length"
RELEASE_FIELDS = ("id,title,released,official,patch,languages.lang,vns.id,vns.rtype,"
                  "producers.name,producers.developer")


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


def _title_similarity(query: str, title: str) -> float:
    """Like similarity(), but forgiving if the folder leaves out the subtitle.

    Such a match stays just below what the interface accepts with a plain
    Enter, because sequels often share their main title.
    """
    main_title = re.split(r"\s*[~～:：]\s*|\s+[-–—]\s*", title, maxsplit=1)[0]
    return max(similarity(query, title), 0.84 * similarity(query, main_title))


def _developers(vn: dict) -> list[str]:
    return [d["name"] for d in vn.get("developers") or [] if d.get("name")]


def _date_similarity(expected: str, released: str | None) -> float:
    actual = format_date(released)
    if actual == UNKNOWN_DATE:
        return 0.5
    for digits, score in ((6, 1.0), (4, 0.8), (2, 0.5)):  # same day, month, year
        if expected[:digits] == actual[:digits]:
            return score
    return 0.0


def score(vn: dict, query: str, date: str = "", producer: str = "") -> float:
    """How well a VN fits the folder, from 0 to 1.

    Only evidence the folder name really contains is counted. A folder that
    is just a title can therefore still reach 100 %.
    """
    names = [vn.get("title"), vn.get("alttitle"), *(vn.get("aliases") or []),
             *(t.get("title") for t in vn.get("titles") or [])]
    title = max((_title_similarity(query, n) for n in names if n), default=0.0)
    evidence = [(0.6, title)]
    if date and vn.get("released"):
        evidence.append((0.2, _date_similarity(date, vn["released"])))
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


def parts_from(vn: dict, release: dict | None) -> NameParts:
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
        producer=names[0] if names else UNKNOWN_PRODUCER,
        date=date,
        length=vn.get("length"),
        title=vn.get("title") or "Unknown Title",
    )


# ------------------------------------------------------------------ client

class VndbClient:
    """Reads from VNDB on one background thread.

    The single thread lets the next folder load while the user is still
    deciding on the current one, and keeps requests polite and in order.
    """

    def __init__(self) -> None:
        self._session = requests.Session()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vndb")
        self._closing = threading.Event()
        self._folders: dict[str, Future] = {}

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
            found = self._post("vn", {"filters": ["id", "=", vn_id[1].lower()], "fields": VN_FIELDS})
            return [Candidate(vn, 1.0) for vn in found]  # the user named it exactly
        found = self._post("vn", {
            "filters": ["search", "=", query], "fields": VN_FIELDS,
            "sort": "searchrank", "results": 25,
        })
        scored = [Candidate(vn, score(vn, query, parsed.date, parsed.producer)) for vn in found]
        return sorted(scored, key=lambda c: c.score, reverse=True)[:MAX_CANDIDATES]

    def _find(self, parsed: ParsedFolder) -> SearchResult:
        for query in search_terms(parsed.title):
            candidates = self._search(query, parsed)
            if candidates:
                return SearchResult(query, candidates)
        return SearchResult(parsed.title, [])

    # -- public API

    @staticmethod
    def _wait(future: Future):
        # Short waits, because Windows ignores Ctrl+C during one long wait.
        while True:
            try:
                return future.result(timeout=0.2)
            except FutureTimeout:
                if future.done():
                    return future.result()

    def prefetch(self, parsed: ParsedFolder) -> None:
        if parsed.name not in self._folders:
            self._folders[parsed.name] = self._pool.submit(self._find, parsed)

    def find(self, parsed: ParsedFolder) -> SearchResult:
        """Candidates for a folder; instant if they were prefetched."""
        self.prefetch(parsed)
        try:
            return self._wait(self._folders[parsed.name])
        except VndbError:
            del self._folders[parsed.name]               # so that a retry asks again
            raise

    def search(self, query: str, parsed: ParsedFolder) -> SearchResult:
        return SearchResult(query, self._wait(self._pool.submit(self._search, query, parsed)))

    def releases(self, vn: dict, folder_date: str = "") -> list[dict]:
        found = self._wait(self._pool.submit(self._post, "release", {
            "filters": ["vn", "=", ["id", "=", vn["id"]]],
            "fields": RELEASE_FIELDS, "sort": "released", "results": 100,
        }))
        return sort_releases(found, vn, folder_date)

    def close(self) -> None:
        self._closing.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
