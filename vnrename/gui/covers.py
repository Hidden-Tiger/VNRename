"""Cover pictures: loaded in the background, hidden if VNDB flags them.

What keeps them quick:
* only covers that are actually on screen are requested, small versions first
* the next folder's covers are loaded ahead, while the user is still deciding
* what is on screen always goes before what is loaded ahead, and requests that
  have scrolled or clicked away are dropped before they start
* connections stay open between pictures
* decoding happens in the background, and each cover is scaled only once
"""

from __future__ import annotations

import threading
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests
from PyQt6.QtCore import QObject, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import QWidget

from .style import theme

WORKERS = 6
MAX_BYTES = 8 * 1024 * 1024          # per download
MAX_MEMORY = 96 * 1024 * 1024        # for all pictures kept in memory
MAX_PIXELS = 700                     # longest side worth keeping, enough for Details on a sharp display
BLUR, COVER, SHOW = "blur", "cover", "show"


def is_sensitive(image: dict | None) -> bool:
    """True if voters called the picture suggestive or violent, or nobody voted."""
    if not image:
        return False
    ratings = (image.get("sexual"), image.get("violence"))
    return any(r is None or r >= 1 for r in ratings)


def is_withheld(image: dict | None, mode: str) -> bool:
    """True if the picture is hidden completely, so it needn't be loaded at all."""
    return mode == COVER and is_sensitive(image)


def cover_url(image: dict | None, large: bool = False) -> str:
    image = image or {}
    return (image.get("url") if large else image.get("thumbnail") or image.get("url")) or ""


class CoverLoader(QObject):
    """Downloads each picture once. ``loaded`` also tells about failed ones."""

    loaded = pyqtSignal(str)
    _downloaded = pyqtSignal(str, QImage)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="covers")
        self._local = threading.local()                  # one connection per worker
        self._lock = threading.Lock()                    # guards the next two
        self._wanted: list[str] = []                     # on screen: newest first
        self._ahead: deque[str] = deque()                # for later: oldest first
        self._busy: set[str] = set()                     # waiting or loading; main thread only
        self._pictures: OrderedDict[str, QPixmap] = OrderedDict()
        self._memory = 0
        self._failed: set[str] = set()
        self._downloaded.connect(self._store)

    # -- asking for pictures (main thread)

    def get(self, url: str) -> QPixmap | None:
        """The picture if it is here already; otherwise load it as soon as possible."""
        picture = self._pictures.get(url)
        if picture is not None:
            self._pictures.move_to_end(url)              # recently used ones are kept longest
            return picture
        if not url or url in self._failed:
            return None
        with self._lock:
            if url in self._ahead:                       # it is needed now after all
                self._ahead.remove(url)
                self._wanted.append(url)
        if url not in self._busy:
            self._request(url, self._wanted)
        return None

    def load_ahead(self, url: str) -> None:
        """Load a picture that will probably be needed soon."""
        if url and url not in self._busy and url not in self._pictures and url not in self._failed:
            self._request(url, self._ahead)

    def _request(self, url: str, queue) -> None:
        self._busy.add(url)
        with self._lock:
            queue.append(url)
        self._pool.submit(self._work)                    # one job per picture, whichever is most urgent then

    def forget_waiting(self) -> None:
        """Drop requests from a list that is no longer shown."""
        with self._lock:
            dropped, self._wanted[:] = list(self._wanted), []
        self._busy.difference_update(dropped)

    def failed(self, url: str) -> bool:
        return url in self._failed

    def allow_retry(self, url: str) -> None:
        self._failed.discard(url)

    # -- loading (worker threads)

    def _work(self) -> None:
        with self._lock:
            if self._wanted:
                url = self._wanted.pop()
            elif self._ahead:
                url = self._ahead.popleft()
            else:
                return
        image = self._download(url)
        try:
            self._downloaded.emit(url, image)
        except RuntimeError:
            pass                                         # the window was closed meanwhile

    def _download(self, url: str) -> QImage:
        """The decoded picture, or an empty image if anything went wrong."""
        address = urlparse(url)
        host = address.hostname or ""
        if address.scheme != "https" or not (host == "vndb.org" or host.endswith(".vndb.org")):
            return QImage()
        session = getattr(self._local, "session", None)
        if session is None:
            session = self._local.session = requests.Session()
        try:
            with session.get(url, timeout=15, stream=True) as response:
                response.raise_for_status()
                data = bytearray()
                # Reading to the end is what lets the connection be used again.
                for block in response.iter_content(64 * 1024):
                    data += block
                    if len(data) > MAX_BYTES:
                        return QImage()
        except (requests.RequestException, OSError):
            return QImage()                              # a missing cover is not worth a message
        image = QImage.fromData(bytes(data))
        if max(image.width(), image.height()) > MAX_PIXELS:
            image = image.scaled(MAX_PIXELS, MAX_PIXELS, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        return image

    # -- receiving (main thread)

    def _store(self, url: str, image: QImage) -> None:
        self._busy.discard(url)
        if image.isNull():
            self._failed.add(url)
        elif url not in self._pictures:
            self._pictures[url] = QPixmap.fromImage(image)
            self._memory += self._size(self._pictures[url])
            while self._memory > MAX_MEMORY and len(self._pictures) > 1:
                _, oldest = self._pictures.popitem(last=False)
                self._memory -= self._size(oldest)
        self.loaded.emit(url)

    @staticmethod
    def _size(picture: QPixmap) -> int:
        return picture.width() * picture.height() * 4

    def close(self) -> None:
        self.forget_waiting()
        with self._lock:
            self._ahead.clear()
        self._pool.shutdown(wait=False, cancel_futures=True)


class Cover(QWidget):
    """Shows one picture at a fixed size, cropped to fill it."""

    def __init__(self, loader: CoverLoader, width: int, height: int, mode: str = BLUR) -> None:
        super().__init__()
        self.setFixedSize(width, height)
        self._loader, self._mode = loader, mode
        self._image: dict | None = None
        self._url = self._preview_url = ""
        self._ready: tuple[object, QPixmap] | None = None    # what it was made from, and the result
        loader.loaded.connect(self._on_loaded)

    def show_image(self, image: dict | None, large: bool = False) -> None:
        self._image = image
        self._url = cover_url(image, large)
        # The small version is usually here already and fills the wait for the large one.
        self._preview_url = cover_url(image) if large else ""
        self._loader.allow_retry(self._url)
        self._explain()
        self.update()

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self._explain()
        self.update()

    def _explain(self) -> None:
        self.setToolTip("Hidden because VNDB flags this picture. You can change this in Options."
                        if self._hidden() else "")

    def _hidden(self) -> bool:
        return self._mode != SHOW and is_sensitive(self._image)

    def _on_loaded(self, url: str) -> None:
        if url and url in (self._url, self._preview_url):
            self.update()

    def _scaled(self, url: str, picture: QPixmap) -> QPixmap:
        """The picture at its final size, made once and then reused."""
        ratio = self.devicePixelRatioF()
        made_from = (url, self._hidden(), ratio)
        if self._ready is None or self._ready[0] != made_from:
            smooth = Qt.TransformationMode.SmoothTransformation
            if self._hidden():                           # shrink to a few pixels and enlarge again
                picture = picture.scaled(6, 8, Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
            result = picture.scaled(self.size() * ratio, Qt.AspectRatioMode.KeepAspectRatioByExpanding, smooth)
            result.setDevicePixelRatio(ratio)
            self._ready = (made_from, result)
        return self._ready[1]

    def _current(self) -> QPixmap | None:
        """The best version available now; asks for anything still missing."""
        if self._ready and self._ready[0] == (self._url, self._hidden(), self.devicePixelRatioF()):
            return self._ready[1]
        for url in filter(None, (self._url, self._preview_url)):
            picture = self._loader.get(url)
            if picture is not None:
                return self._scaled(url, picture)
        return None

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(self.rect()), 4, 4)
        painter.setClipPath(outline)
        painter.fillRect(self.rect(), QColor(theme().border))
        text = ""
        picture = None
        if is_withheld(self._image, self._mode):
            text = "Hidden"
        else:
            picture = self._current()
            if picture is None:
                text = "…" if self._url and not self._loader.failed(self._url) else "No\ncover"
        if picture is None:
            painter.setPen(QColor(theme().dim))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, text)
            return
        size = picture.deviceIndependentSize()
        painter.drawPixmap(int((self.width() - size.width()) / 2), int((self.height() - size.height()) / 2), picture)
