"""Colours, sizes and widget styles, for light and dark themes."""

from __future__ import annotations

import re
from dataclasses import dataclass

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPalette, QPen
from PyQt6.QtWidgets import QApplication, QProxyStyle, QStyle


@dataclass(frozen=True)
class Theme:
    window: str
    panel: str
    field: str
    border: str
    text: str
    dim: str
    accent: str
    on_accent: str
    selected: str
    ok: str
    warn: str
    danger: str
    # Parts of a folder name, in the same hues as the terminal version.
    producer: str
    date: str
    length: str
    flags: str
    tags: str


LIGHT = Theme(
    window="#EEF1F4", panel="#FFFFFF", field="#FFFFFF", border="#CFD6DE", text="#18212B", dim="#566474",
    accent="#0B6E69", on_accent="#FFFFFF", selected="#DCEFEE", ok="#1B7A45", warn="#8A5A00", danger="#B3261E",
    producer="#0B6E69", date="#1B7A45", length="#2459B3", flags="#8A5A00", tags="#9A2F7C",
)
DARK = Theme(
    window="#14181D", panel="#1C2229", field="#14181D", border="#36404B", text="#E7EBEF", dim="#9DAAB8",
    accent="#4FC4BC", on_accent="#08201F", selected="#21403F", ok="#7CCF9A", warn="#E5B75C", danger="#F28B82",
    producer="#6FD3CC", date="#8AD7A6", length="#8FB6F7", flags="#E5B75C", tags="#EBA0D5",
)

_current = LIGHT
_scale = 1.0                         # text size chosen by the user, 1.0 is normal
_colours = "system"                  # or "light" or "dark", if the user chose one
_normal_size = 0.0                   # the system's own text size, in points


def theme() -> Theme:
    return _current


def scaled(pixels: float) -> int:
    """A size that grows and shrinks together with the text."""
    return round(pixels * _scale)


def set_look(text_size: int, colours: str) -> None:
    """Text size in percent. Takes effect with the next ``apply_theme``."""
    global _scale, _colours
    _scale, _colours = text_size / 100, colours


class AppStyle(QProxyStyle):
    """Fusion with checkboxes that stay visible on a dark background."""

    def __init__(self) -> None:
        super().__init__("Fusion")

    def pixelMetric(self, metric, option=None, widget=None) -> int:
        if metric in (QStyle.PixelMetric.PM_IndicatorWidth, QStyle.PixelMetric.PM_IndicatorHeight):
            return scaled(14)
        return super().pixelMetric(metric, option, widget)

    def drawPrimitive(self, element, option, painter, widget=None) -> None:
        boxes = (QStyle.PrimitiveElement.PE_IndicatorCheckBox, QStyle.PrimitiveElement.PE_IndicatorItemViewItemCheck)
        if element not in boxes:
            super().drawPrimitive(element, option, painter, widget)
            return
        t = theme()
        on = bool(option.state & QStyle.StateFlag.State_On)
        focus = bool(option.state & QStyle.StateFlag.State_HasFocus)
        box = QRectF(option.rect).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(t.accent if on or focus else t.dim), 2 if focus and not on else 1))
        painter.setBrush(QColor(t.accent if on else t.field))
        painter.drawRoundedRect(box, 3, 3)
        if on:
            x, y, s = box.x(), box.y(), box.width()
            painter.setPen(QPen(QColor(t.on_accent), 1.8, cap=Qt.PenCapStyle.RoundCap,
                                join=Qt.PenJoinStyle.RoundJoin))
            painter.drawPolyline([QPointF(x + s * a, y + s * b) for a, b in ((.24, .52), (.43, .71), (.77, .31))])
        painter.restore()


def apply_theme(app: QApplication) -> None:
    """Use the chosen colours and text size; by default, the colours follow the system."""
    global _current, _normal_size
    _normal_size = _normal_size or app.font().pointSizeF()
    font = app.font()
    font.setPointSizeF(_normal_size * _scale)
    app.setFont(font)
    dark = _colours == "dark" or (_colours == "system" and app.styleHints().colorScheme() == Qt.ColorScheme.Dark)
    _current = t = DARK if dark else LIGHT
    palette = QPalette()
    role = QPalette.ColorRole
    for r, colour in (
        (role.Window, t.window), (role.Base, t.field), (role.AlternateBase, t.panel), (role.Button, t.panel),
        (role.Text, t.text), (role.WindowText, t.text), (role.ButtonText, t.text), (role.ToolTipText, t.text),
        (role.ToolTipBase, t.panel), (role.PlaceholderText, t.dim), (role.Highlight, t.accent),
        (role.HighlightedText, t.on_accent), (role.Link, t.accent), (role.Accent, t.accent),
    ):
        palette.setColor(r, QColor(colour))
    for r in (role.Text, role.WindowText, role.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, r, QColor(t.dim))
    app.setPalette(palette)
    # Two-digit sizes hold text, so they follow it. Borders and gaps stay as they are.
    app.setStyleSheet(re.sub(r"\b(\d\d)px", lambda m: f"{scaled(int(m[1]))}px", _STYLE.format(**vars(t))))


_STYLE = """
QWidget#panel {{ background: {panel}; border: 1px solid {border}; border-radius: 8px; }}
QWidget#bar {{ background: {panel}; border: 0; }}
QWidget#topbar {{ background: {panel}; border: 0; border-bottom: 1px solid {border}; }}
QWidget#bottombar {{ background: {panel}; border: 0; border-top: 1px solid {border}; }}
QWidget#card {{ background: {window}; border: 1px solid {border}; border-radius: 6px; }}
QScrollArea, QScrollArea > QWidget > QWidget#clear {{ background: transparent; border: 0; }}

QFrame#notice {{ background: {panel}; border: 1px solid {accent}; border-radius: 6px; margin-bottom: 10px; }}

QLabel#step {{ background: {accent}; color: {on_accent}; border-radius: 11px; font-weight: 600; }}
QLabel#stepIdle {{ background: transparent; color: {dim}; border: 1px solid {border}; border-radius: 11px; }}
QLabel#heading {{ font-weight: 600; }}
QLabel#dim {{ color: {dim}; }}
QLabel#genre {{ background: {selected}; color: {text}; border-radius: 7px; padding: 2px 9px; }}
QLabel#theme {{ background: transparent; color: {dim}; border: 1px solid {border}; border-radius: 7px;
    padding: 1px 8px; }}
QFrame#line {{ background: {border}; border: 0; max-height: 1px; min-height: 1px; }}

QMenu {{ background: {panel}; color: {text}; border: 1px solid {border}; padding: 4px; }}
QMenu::item {{ padding: 5px 24px; border-radius: 4px; }}
QMenu::item:selected {{ background: {selected}; }}
QMenu::item:disabled {{ color: {dim}; }}
QMenu::separator {{ height: 1px; background: {border}; margin: 4px 8px; }}

QLineEdit, QComboBox {{
    background: {field}; color: {text}; border: 1px solid {border}; border-radius: 5px;
    padding: 0 8px; min-height: 30px;
}}
QLineEdit:focus, QComboBox:focus {{ border: 2px solid {accent}; padding: 0 7px; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {dim}; background: {window}; }}
QComboBox::drop-down {{ border: 0; width: 24px; }}
QComboBox QAbstractItemView {{ background: {panel}; color: {text}; selection-background-color: {selected};
    selection-color: {text}; border: 1px solid {border}; }}

QPushButton {{
    background: {panel}; color: {text}; border: 1px solid {border}; border-radius: 5px;
    padding: 0 14px; min-height: 30px;
}}
QPushButton:hover {{ border-color: {dim}; }}
QPushButton:pressed {{ background: {selected}; }}
QPushButton:focus {{ border: 2px solid {accent}; padding: 0 13px; }}
QPushButton:disabled {{ color: {dim}; background: {window}; }}
QPushButton#primary {{ background: {accent}; color: {on_accent}; border-color: {accent}; font-weight: 600; }}
QPushButton#primary:focus {{ border-color: {text}; }}
QPushButton#primary:disabled {{ background: {window}; color: {dim}; border-color: {border}; font-weight: 400; }}
QPushButton::menu-indicator {{ image: none; width: 0; }}
QPushButton#toggle {{ min-height: 24px; padding: 0 9px; border-radius: 12px; }}
QPushButton#toggle:focus {{ padding: 0 8px; }}
QPushButton#toggle:checked {{ background: {selected}; border-color: {accent}; }}
QPushButton#link {{ border: 0; background: transparent; color: {accent}; padding: 0 4px; min-height: 22px; }}
QPushButton#link:hover, QPushButton#link:focus {{ text-decoration: underline; }}
QPushButton#link:disabled {{ color: {dim}; }}

QListWidget, QTreeWidget, QTableWidget {{
    background: {field}; color: {text}; border: 1px solid {border}; border-radius: 6px; outline: 0;
}}
QListWidget::item {{ border-radius: 5px; margin: 1px 3px; }}
QListWidget#folders::item {{ min-height: 30px; padding-left: 4px; }}
QListWidget::item:hover {{ background: {window}; }}
QListWidget::item:selected {{ background: {selected}; color: {text}; }}
QListWidget#results::item:selected {{ border: 1px solid {accent}; }}
QTreeWidget::item {{ min-height: 26px; }}
QTreeWidget::item:selected, QTableWidget::item:selected {{ background: {selected}; color: {text}; }}
QTableWidget {{ gridline-color: {border}; }}
QTableWidget::item {{ padding: 4px 8px; }}
QHeaderView::section {{ background: {window}; color: {dim}; border: 0; border-bottom: 1px solid {border};
    padding: 6px 8px; }}
QToolTip {{ background: {panel}; color: {text}; border: 1px solid {border}; padding: 4px; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {border}; border-radius: 4px; min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: {dim}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: transparent; }}
"""
