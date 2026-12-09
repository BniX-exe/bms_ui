"""Özel çizimli göstergeler."""
from __future__ import annotations

import math
from typing import List, Optional

from PySide6.QtCore import QRectF, Qt, QSize
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QBrush, QLinearGradient
from PySide6.QtWidgets import QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ..config import Limits

# Renk paleti (koyu tema)
C_BG = QColor("#1b1f24")
C_PANEL = QColor("#242a31")
C_GRID = QColor("#3a424c")
C_TEXT = QColor("#e6e9ed")
C_MUTED = QColor("#8b95a1")
C_OK = QColor("#3fb68b")
C_WARN = QColor("#e8a23a")
C_FAULT = QColor("#e5534b")
C_BAL = QColor("#5aa9e6")
C_ACCENT = QColor("#5aa9e6")

LEVEL_COLORS = {-1: C_OK, 0: C_OK, 1: C_WARN, 2: C_FAULT}


class Card(QFrame):
    """Başlıklı panel."""

    def __init__(self, title: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(12, 10, 12, 12)
        self.lay.setSpacing(8)
        if title:
            t = QLabel(title)
            t.setObjectName("cardTitle")
            self.lay.addWidget(t)


class ValueTile(QFrame):
    """Büyük sayısal gösterge: başlık, değer, birim, alt yazı."""

    def __init__(self, title: str, unit: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("tile")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(0)
        self.title = QLabel(title)
        self.title.setObjectName("tileTitle")
        self.value = QLabel("—")
        self.value.setObjectName("tileValue")
        self.sub = QLabel("")
        self.sub.setObjectName("tileSub")
        self.sub.setWordWrap(True)
        self.unit = unit
        lay.addWidget(self.title)
        lay.addWidget(self.value)
        lay.addWidget(self.sub)

    def set(self, text: str, sub: str = "", color: Optional[QColor] = None) -> None:
        self.value.setText(f"{text}<span style='font-size:13px; color:#8b95a1'> {self.unit}</span>")
        self.sub.setText(sub)
        c = (color or C_TEXT).name()
        self.value.setStyleSheet(f"color:{c}")


class SocGauge(QWidget):
    """Halka şeklinde SoC göstergesi."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.soc: Optional[float] = None
        self.label = "SoC"
        self.setMinimumSize(170, 170)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)

    def set(self, soc: Optional[float], label: str) -> None:
        self.soc = soc
        self.label = label
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(190, 190)

    def paintEvent(self, ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        side = min(self.width(), self.height()) - 16
        r = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
        pen = QPen(C_GRID, 14, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(r, 225 * 16, -270 * 16)
        if self.soc is not None:
            soc = max(0.0, min(100.0, self.soc))
            col = C_FAULT if soc < 10 else C_WARN if soc < 25 else C_OK
            pen.setColor(col)
            p.setPen(pen)
            p.drawArc(r, 225 * 16, int(-270 * 16 * soc / 100.0))
        p.setPen(C_TEXT)
        f = QFont(self.font())
        f.setPointSizeF(max(14.0, side / 7.5))
        f.setBold(True)
        p.setFont(f)
        txt = "—" if self.soc is None else f"%{self.soc:.1f}"
        p.drawText(r.adjusted(0, -side * 0.12, 0, -side * 0.12), Qt.AlignCenter, txt)
        f.setPointSizeF(max(7.5, side / 22))
        f.setBold(False)
        p.setFont(f)
        p.setPen(C_MUTED)
        lr = QRectF(r.x() + side * 0.2, r.center().y() + side * 0.06, side * 0.6, side * 0.3)
        p.drawText(lr, Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, self.label)


class CellBarsWidget(QWidget):
    """Hücre gerilimlerini dikey çubuklarla gösterir.

    Çubuk ölçeği alt arıza limitinden üst arıza limitine kadardır; uyarı
    limitleri kesikli çizgiyle işaretlenir. Dengelenen hücrede mavi çerçeve
    ve "⚡ dengeleme" etiketi görünür. En düşük/en yüksek hücre işaretlenir.
    """

    def __init__(self, limits: Limits, parent=None) -> None:
        super().__init__(parent)
        self.limits = limits
        self.volts: List[float] = []
        self.balance_mask = 0
        self.setMinimumHeight(260)
        self.setMouseTracking(True)

    def set_data(self, volts: List[float], balance_mask: int) -> None:
        self.volts = list(volts)
        self.balance_mask = balance_mask
        self.update()

    def _y(self, v: float, top: float, h: float) -> float:
        lo = self.limits.cell_uv_fault - 0.1
        hi = self.limits.cell_ov_fault + 0.05
        frac = (v - lo) / (hi - lo)
        return top + h * (1.0 - max(0.0, min(1.0, frac)))

    def paintEvent(self, ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        L = self.limits
        w, h = self.width(), self.height()
        left, right, top, bottom = 52, 10, 28, 46
        ph = h - top - bottom
        pw = w - left - right
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        p.setFont(f)

        # Limit çizgileri
        last_label_y = -100.0
        for v, col, label, style in (
            (L.cell_ov_fault, C_FAULT, f"{L.cell_ov_fault:.2f}", Qt.SolidLine),
            (L.cell_ov_warn, C_WARN, f"{L.cell_ov_warn:.2f}", Qt.DashLine),
            (L.cell_uv_warn, C_WARN, f"{L.cell_uv_warn:.2f}", Qt.DashLine),
            (L.cell_uv_fault, C_FAULT, f"{L.cell_uv_fault:.2f}", Qt.SolidLine),
        ):
            y = self._y(v, top, ph)
            p.setPen(QPen(col, 1, style))
            p.drawLine(left, int(y), w - right, int(y))
            p.setPen(col)
            ly = y if abs(y - last_label_y) >= 13 else last_label_y + 13
            last_label_y = ly
            p.drawText(QRectF(0, ly - 8, left - 6, 16), Qt.AlignRight | Qt.AlignVCenter, label)

        n = len(self.volts)
        if n == 0:
            p.setPen(C_MUTED)
            p.drawText(self.rect(), Qt.AlignCenter, "Veri bekleniyor…")
            return
        vmin, vmax = min(self.volts), max(self.volts)
        slot = pw / n
        bw = min(70.0, slot * 0.62)
        for i, v in enumerate(self.volts):
            cx = left + slot * (i + 0.5)
            x = cx - bw / 2
            y = self._y(v, top, ph)
            base = top + ph
            if v >= L.cell_ov_fault or v <= L.cell_uv_fault:
                col = C_FAULT
            elif v >= L.cell_ov_warn or v <= L.cell_uv_warn:
                col = C_WARN
            else:
                col = C_OK
            # gövde
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C_PANEL).lighter(125))
            p.drawRoundedRect(QRectF(x, top, bw, ph), 5, 5)
            grad = QLinearGradient(0, y, 0, base)
            grad.setColorAt(0, col.lighter(115))
            grad.setColorAt(1, col.darker(160))
            p.setBrush(QBrush(grad))
            p.drawRoundedRect(QRectF(x, y, bw, base - y), 5, 5)
            # dengeleme
            bal = bool(self.balance_mask & (1 << i))
            if bal:
                p.setPen(QPen(C_BAL, 3))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(QRectF(x - 3, top - 3, bw + 6, ph + 6), 7, 7)
            # değer
            fb = QFont(f)
            fb.setBold(True)
            fb.setPointSizeF(10)
            p.setFont(fb)
            p.setPen(C_TEXT)
            p.drawText(QRectF(cx - slot / 2, top - 24, slot, 20), Qt.AlignCenter, f"{v:.3f}")
            p.setFont(f)
            if n > 1:
                d_mv = (v - vmin) * 1000
                p.setPen(C_BAL if bal else C_MUTED)
                p.drawText(QRectF(x, top + 4, bw, 16), Qt.AlignCenter, f"+{d_mv:.0f} mV")
            p.setPen(C_MUTED)
            tag = f"H{i + 1}"
            if n > 1 and v == vmax and vmax != vmin:
                tag += " ▲"
            elif n > 1 and v == vmin and vmax != vmin:
                tag += " ▼"
            p.drawText(QRectF(cx - slot / 2, base + 4, slot, 16), Qt.AlignCenter, tag)
            if bal:
                p.setPen(C_BAL)
                p.drawText(QRectF(cx - slot / 2, base + 20, slot, 16), Qt.AlignCenter, "⚡ deng.")


class TempTile(QFrame):
    def __init__(self, idx: int, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("tile")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(0)
        self.t = QLabel(f"T{idx + 1}")
        self.t.setObjectName("tileTitle")
        self.v = QLabel("—")
        self.v.setObjectName("tempValue")
        lay.addWidget(self.t)
        lay.addWidget(self.v)

    def set(self, t: float, limits: Limits) -> None:
        if t is None or math.isnan(t):
            self.v.setText("açık devre")
            self.v.setStyleSheet(f"color:{C_WARN.name()}; font-size:14px")
            return
        if t >= limits.temp_ot_fault or t <= limits.temp_ut_fault:
            c = C_FAULT
        elif t >= limits.temp_ot_warn or t <= limits.temp_ut_warn:
            c = C_WARN
        else:
            c = C_TEXT
        self.v.setText(f"{t:.1f} °C")
        self.v.setStyleSheet(f"color:{c.name()}")


class Led(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.color = C_MUTED
        self.setFixedSize(14, 14)

    def set(self, color: QColor) -> None:
        self.color = color
        self.update()

    def paintEvent(self, ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self.color)
        p.drawEllipse(1, 1, 12, 12)


STYLE = """
QWidget { background: #1b1f24; color: #e6e9ed; font-size: 13px; }
QMainWindow::separator { background: #1b1f24; }
#card, #tile { background: #242a31; border: 1px solid #2f363e; border-radius: 10px; }
#cardTitle { color: #8b95a1; font-size: 12px; font-weight: 600; letter-spacing: 0.5px;
             background: transparent; text-transform: uppercase; }
#tileTitle { color: #8b95a1; font-size: 12px; background: transparent; }
#tileValue { font-size: 26px; font-weight: 700; background: transparent; }
#tileSub { color: #8b95a1; font-size: 11px; background: transparent; }
#tempValue { font-size: 18px; font-weight: 600; background: transparent; }
#card QLabel, #tile QLabel, #card QCheckBox { background: transparent; }
#banner { border-radius: 8px; padding: 6px 14px; font-size: 15px; font-weight: 700; }
QPushButton { background: #2f363e; border: 1px solid #3a424c; border-radius: 6px; padding: 5px 12px; }
QPushButton:hover { background: #3a424c; }
QPushButton:pressed { background: #454e59; }
QPushButton#primary { background: #2d6ea3; border-color: #3a85c2; font-weight: 600; }
QPushButton#primary:hover { background: #3a85c2; }
QPushButton#danger { background: #8a2f2a; border-color: #a53a34; }
QPushButton:checked { background: #8a2f2a; border-color: #a53a34; }
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {
    background: #1b1f24; border: 1px solid #3a424c; border-radius: 5px; padding: 3px 6px; }
QComboBox QAbstractItemView { background: #242a31; selection-background-color: #2d6ea3; }
QTabWidget::pane { border: 1px solid #2f363e; border-radius: 8px; top: -1px; background: #242a31; }
QTabBar::tab { background: #1b1f24; padding: 6px 14px; border: 1px solid #2f363e;
               border-bottom: none; border-top-left-radius: 6px; border-top-right-radius: 6px; }
QTabBar::tab:selected { background: #242a31; color: #5aa9e6; }
QTableWidget { background: #242a31; gridline-color: #2f363e; border: none; }
QHeaderView::section { background: #2f363e; border: none; padding: 4px; color: #8b95a1; }
QPlainTextEdit { background: #15181c; border: 1px solid #2f363e; border-radius: 6px;
                 font-family: Consolas, 'DejaVu Sans Mono', monospace; font-size: 12px; }
QStatusBar { background: #15181c; color: #8b95a1; }
QGroupBox { border: 1px solid #2f363e; border-radius: 8px; margin-top: 14px; padding-top: 6px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #8b95a1; }
QCheckBox { spacing: 6px; }
QCheckBox:disabled { color: #6b7580; }
QCheckBox::indicator { width: 14px; height: 14px; border: 1px solid #6b7580; border-radius: 3px;
                       background: #1b1f24; }
QCheckBox::indicator:hover { border-color: #5aa9e6; }
QCheckBox::indicator:checked { background: #3a85c2; border-color: #5aa9e6; }
QCheckBox::indicator:disabled { background: #2a3038; border-color: #3a424c; }
QCheckBox::indicator:checked:disabled { background: #34506a; }
QScrollArea { border: none; }
"""
