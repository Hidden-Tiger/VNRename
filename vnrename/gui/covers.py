"""Cover pictures: loaded in the background, hidden if VNDB flags them."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests
from PyQt6.QtCore import QObject, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import QWidget

from .style import theme

MAX_BYTES = 8 * 1024 * 1024
BLUR, COVER, SHOW = "blur", "cover", "show"


def is_sensitive(image: dict | None) -> bool:
    """True if voters called the picture suggestive or violent, or nobody voted."""
    if not image:
        return False
    ratings = (image.get("sexual"), image.get("violence"))
    return any(r is None or r >= 1 for r in ratings)


class CoverLoader(QObject):
    """Downloads each picture once. ``loaded`` also tells about failed ones."""

    loaded = pyqtSignal(str)
    _downloaded = pyqtSignal(str, bytes)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="covers")
        self._pictures: dict[str, QPixmap] = {}
        self._requested: set[str] = set()
        self._failed: set[str] = set()
        self._downloaded.connect(self._store)

    def get(self, url: str) -> QPixmap | None:
        """The picture if it is here already; otherwise start loading it."""
        if url and url not in self._requested:
            self._requested.add(url)
            self._pool.submit(self._download, url)
        return self._pictures.get(url)

    def failed(self, url: str) -> bool:
        return url in self._failed

    def _download(self, url: str) -> None:
        data = b""
        try:
            address = urlparse(url)
            if address.scheme == "https" and (address.hostname or "").endswith("vndb.org"):
                with requests.get(url, timeout=15, stream=True) as response:
                    response.raise_for_status()
                    data = response.raw.read(MAX_BYTES, decode_content=True)
        except (requests.RequestException, OSError):
            pass                                         # a missing cover is not worth a message
        try:
            self._downloaded.emit(url, data)
        except RuntimeError:
            pass                                         # the window was closed meanwhile

    def _store(self, url: str, data: bytes) -> None:
        image = QImage.fromData(data)
        if not image.isNull():
            self._pictures[url] = QPixmap.fromImage(image)
        else:
            self._failed.add(url)
        self.loaded.emit(url)

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


class Cover(QWidget):
    """Shows one picture at a fixed size, cropped to fill it."""

    def __init__(self, loader: CoverLoader, width: int, height: int, mode: str = BLUR) -> None:
        super().__init__()
        self.setFixedSize(width, height)
        self._loader, self._mode = loader, mode
        self._url, self._sensitive = "", False
        loader.loaded.connect(self._on_loaded)

    def show_image(self, image: dict | None, large: bool = False) -> None:
        image = image or {}
        self._url = (image.get("url") if large else image.get("thumbnail") or image.get("url")) or ""
        self._sensitive = is_sensitive(image)
        self.setToolTip("Hidden because VNDB flags this picture. You can change this in Options."
                        if self._hidden() else "")
        self.update()

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self.update()

    def _hidden(self) -> bool:
        return self._sensitive and self._mode != SHOW

    def _on_loaded(self, url: str) -> None:
        if url == self._url:
            self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(self.rect()), 4, 4)
        painter.setClipPath(outline)
        painter.fillRect(self.rect(), QColor(theme().border))
        picture = self._loader.get(self._url) if self._url else None
        if picture is None:
            painter.setPen(QColor(theme().dim))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "…" if self._url and not self._loader.failed(self._url) else "No\ncover")
            return
        if self._hidden() and self._mode == COVER:
            painter.setPen(QColor(theme().text))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Hidden")
            return
        smooth = Qt.TransformationMode.SmoothTransformation
        if self._hidden():                               # shrink to a few pixels and enlarge again
            picture = picture.scaled(6, 8, Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
        ratio = self.devicePixelRatioF()
        filled = picture.scaled(self.size() * ratio, Qt.AspectRatioMode.KeepAspectRatioByExpanding, smooth)
        filled.setDevicePixelRatio(ratio)
        size = filled.deviceIndependentSize()
        painter.drawPixmap(int((self.width() - size.width()) / 2), int((self.height() - size.height()) / 2), filled)
