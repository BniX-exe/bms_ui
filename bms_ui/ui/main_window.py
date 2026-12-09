"""Ana pencere."""
from __future__ import annotations

import datetime as dt
import math
import os
import time
from collections import deque
from dataclasses import fields
from typing import Deque, List, Optional

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QColor, QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
                               QScrollArea, QSizePolicy, QSpinBox, QSplitter,
                               QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from .. import __version__
from .. import protocol as P
from ..alarms import FAULT, INFO, LEVEL_NAMES, WARN, AlarmManager
from ..config import AppConfig
from ..estimation import SocEstimator
from ..logger import CsvLogger
from ..model import Snapshot
from ..sim_mcu import PROFILES, SimMcu
from ..soh import SohEstimator
from ..transports import (BqDirectTransport, CanTransport, SerialTransport, SimulatorTransport, Transport,
                          TransportError, list_serial_ports)
from .settings_dialog import SettingsDialog
from .widgets import (C_BAL, C_FAULT, C_MUTED, C_OK, C_TEXT, C_WARN, LEVEL_COLORS, STYLE,
                      Card, CellBarsWidget, Led, SocGauge, TempTile, ValueTile)

SERIES_COLORS = ["#5aa9e6", "#3fb68b", "#e8a23a", "#e5534b", "#b48ead", "#f2cc60",
                 "#56d4dd", "#ff8fab", "#a3be8c", "#d08770", "#88c0d0", "#ebcb8b",
                 "#bf616a", "#8fbcbb", "#c792ea", "#7fdbca"]

pg.setConfigOptions(antialias=True, background="#242a31", foreground="#8b95a1")


class SeriesBuffer:
    """Zaman serisi tamponu (grafikler için)."""

    def __init__(self, maxlen: int = 30000) -> None:
        self.t: Deque[float] = deque(maxlen=maxlen)
        self.y: List[Deque[float]] = []
        self.maxlen = maxlen

    def reset(self, n: int) -> None:
        self.t.clear()
        self.y = [deque(maxlen=self.maxlen) for _ in range(n)]

    def add(self, t: float, values: List[float]) -> None:
        if len(values) != len(self.y):
            self.reset(len(values))
        self.t.append(t)
        for d, v in zip(self.y, values):
            d.append(v)

    def arrays(self, window_s: float):
        if not self.t:
            return np.array([]), []
        t = np.fromiter(self.t, float, len(self.t))
        start = np.searchsorted(t, t[-1] - window_s)
        return t[start:], [np.fromiter(d, float, len(d))[start:] for d in self.y]


class MainWindow(QMainWindow):
    def __init__(self, cfg: AppConfig, autoconnect: bool = False) -> None:
        super().__init__()
        self.cfg = cfg
        self.setWindowTitle(f"BMS İzleme Arayüzü v{__version__} – 8S Li-ion / bq76PL455 + TMS570")
        self.resize(1600, 980)
        self.setStyleSheet(STYLE)

        self.transport: Optional[Transport] = None
        self.sim: Optional[SimMcu] = None
        self.alarms = AlarmManager(cfg.limits)
        self.soc_est = SocEstimator(cfg.cell.capacity_ah, cfg.cell.chemistry, r0_ohm=cfg.cell.r0_mohm / 1000)
        self.soh = self._new_soh(cfg.cell.n_cells)
        self._soh_persist = False
        self._soh_last_event = ""
        self.logger = CsvLogger()
        self.last: Optional[Snapshot] = None
        self.last_rx_host = 0.0
        self.soc: Optional[float] = None
        self._t_offset = 0.0
        self._last_mcu_s: Optional[float] = None
        self._rx_times: Deque[float] = deque(maxlen=50)
        self._lost_frames = 0
        self._last_seq: Optional[int] = None
        self._plots_dirty = False
        self._t0: Optional[float] = None

        self.buf_cells = SeriesBuffer()
        self.buf_temps = SeriesBuffer()
        self.buf_pack = SeriesBuffer()   # [pack_v, current]
        self.buf_soc = SeriesBuffer()

        self._build_ui()
        self._rebuild_dynamic(cfg.cell.n_cells, cfg.cell.n_temps)

        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll)
        self.poll_timer.start(50)
        self.ui_timer = QTimer(self)
        self.ui_timer.timeout.connect(self._refresh_ui)
        self.ui_timer.start(100)
        self.plot_timer = QTimer(self)
        self.plot_timer.timeout.connect(self._refresh_plots)
        self.plot_timer.start(250)

        self._log("Arayüz başlatıldı. Donanım yoksa 'Simülatör' ile deneyebilirsiniz.")
        if autoconnect:
            QTimer.singleShot(0, self._connect)

    # ==================================================================
    # Arayüz kurulumu
    # ==================================================================
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 8, 10, 6)
        root.setSpacing(8)

        root.addWidget(self._build_connection_bar())

        body = QHBoxLayout()
        body.setSpacing(10)
        root.addLayout(body, 1)

        # --- Sol: özet ---
        left = QVBoxLayout()
        left.setSpacing(8)
        self.banner = QLabel("BAĞLI DEĞİL")
        self.banner.setObjectName("banner")
        self.banner.setAlignment(Qt.AlignCenter)
        left.addWidget(self.banner)
        soc_card = Card("Şarj durumu")
        self.gauge = SocGauge()
        self.gauge.setFixedHeight(200)
        soc_card.lay.addWidget(self.gauge)
        self.lbl_ah = QLabel("")
        self.lbl_ah.setStyleSheet("color:#8b95a1; font-size:11px")
        self.lbl_ah.setAlignment(Qt.AlignCenter)
        soc_card.lay.addWidget(self.lbl_ah)
        left.addWidget(soc_card)
        self.t_pack = ValueTile("Paket gerilimi", "V")
        self.t_cur = ValueTile("Akım", "A")
        self.t_pow = ValueTile("Güç", "W")
        self.t_cells = ValueTile("En düşük / en yüksek hücre", "V")
        self.t_temp = ValueTile("Sıcaklık en düşük / en yüksek", "°C")
        self.t_soh = ValueTile("Sağlık durumu (SoH, kapasite)", "%")
        for t in (self.t_pack, self.t_cur, self.t_pow, self.t_cells, self.t_temp, self.t_soh):
            left.addWidget(t)
        left.addStretch(1)
        lw = QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(270)
        body.addWidget(lw)

        # --- Orta: hücreler + grafikler ---
        center = QSplitter(Qt.Vertical)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(8)
        cell_card = Card("Hücre gerilimleri")
        self.cell_bars = CellBarsWidget(self.cfg.limits)
        cell_card.lay.addWidget(self.cell_bars, 1)
        tl.addWidget(cell_card, 3)
        self.temp_card = Card("Sıcaklıklar (bq76PL455 AUX girişleri)")
        self.temp_grid = QGridLayout()
        self.temp_grid.setSpacing(8)
        self.temp_card.lay.addLayout(self.temp_grid)
        tl.addWidget(self.temp_card)
        center.addWidget(top)
        center.addWidget(self._build_tabs())
        center.setSizes([520, 400])
        body.addWidget(center, 1)

        # --- Sağ: kontrol + alarmlar ---
        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(self._build_balance_card())
        self.sim_card = self._build_sim_card()
        right.addWidget(self.sim_card)
        right.addWidget(self._build_alarm_card(), 1)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(360)
        body.addWidget(rw)

        self.status_lbl = QLabel("")
        self.statusBar().addWidget(self.status_lbl, 1)
        self.rate_lbl = QLabel("")
        self.statusBar().addPermanentWidget(self.rate_lbl)
        self.log_lbl = QLabel("Kayıt: kapalı")
        self.statusBar().addPermanentWidget(self.log_lbl)

        m = self.menuBar().addMenu("Dosya")
        a = QAction("Kayıt klasörünü aç", self)
        a.triggered.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.cfg.log_dir)))
        m.addAction(a)
        a = QAction("Grafikleri temizle", self)
        a.triggered.connect(self._clear_plots)
        m.addAction(a)
        m.addSeparator()
        a = QAction("Çıkış", self)
        a.triggered.connect(self.close)
        m.addAction(a)
        m2 = self.menuBar().addMenu("Yardım")
        a = QAction("Hakkında", self)
        a.triggered.connect(self._about)
        m2.addAction(a)

    def _build_connection_bar(self) -> QWidget:
        w = Card()
        w.lay.setContentsMargins(10, 6, 10, 6)
        row = QHBoxLayout()
        w.lay.addLayout(row)
        row.addWidget(QLabel("Bağlantı:"))
        self.cmb_transport = QComboBox()
        self.cmb_transport.addItem("Simülatör", "simulator")
        self.cmb_transport.addItem("TMS570 seri port (BMS protokolü)", "serial")
        self.cmb_transport.addItem("TMS570 CAN (USB-CAN adaptörü)", "can")
        self.cmb_transport.addItem("bq76PL455EVM doğrudan (FTDI kablo)", "bq")
        idx = self.cmb_transport.findData(self.cfg.conn.transport)
        self.cmb_transport.setCurrentIndex(max(0, idx))
        self.cmb_transport.currentIndexChanged.connect(self._transport_changed)
        row.addWidget(self.cmb_transport)

        self.conn_stack = QStackedWidget()
        self.conn_stack.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        # simülatör
        sw = QWidget()
        sl = QHBoxLayout(sw)
        sl.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel("Donanım gerekmez – benzetim verisi üretilir")
        lbl.setStyleSheet("color:#8b95a1")
        sl.addWidget(lbl)
        sl.addStretch()
        self.conn_stack.addWidget(sw)
        # seri
        sw = QWidget()
        sl = QHBoxLayout(sw)
        sl.setContentsMargins(0, 0, 0, 0)
        self.cmb_port = QComboBox()
        self.cmb_port.setEditable(True)
        self.cmb_port.setMinimumWidth(140)
        btn_ref = QPushButton("↻")
        btn_ref.setToolTip("Portları yenile")
        btn_ref.clicked.connect(self._refresh_ports)
        self.cmb_baud = QComboBox()
        self.cmb_baud.setEditable(True)
        self.cmb_baud.addItems(["115200", "230400", "460800", "921600", "57600", "9600"])
        self.cmb_baud.setCurrentText(str(self.cfg.conn.serial_baud))
        sl.addWidget(QLabel("Port"))
        sl.addWidget(self.cmb_port)
        sl.addWidget(btn_ref)
        sl.addWidget(QLabel("Baud"))
        sl.addWidget(self.cmb_baud)
        sl.addStretch()
        self.conn_stack.addWidget(sw)
        # CAN
        sw = QWidget()
        sl = QHBoxLayout(sw)
        sl.setContentsMargins(0, 0, 0, 0)
        self.cmb_can_if = QComboBox()
        self.cmb_can_if.setEditable(True)
        self.cmb_can_if.addItems(["pcan", "slcan", "gs_usb", "kvaser", "ixxat", "socketcan", "virtual"])
        self.cmb_can_if.setCurrentText(self.cfg.conn.can_interface)
        self.ed_can_ch = QLineEdit(self.cfg.conn.can_channel)
        self.ed_can_ch.setMinimumWidth(130)
        self.ed_can_ch.setToolTip("pcan: PCAN_USBBUS1, slcan: COM5 veya /dev/ttyACM0, socketcan: can0")
        self.cmb_can_br = QComboBox()
        self.cmb_can_br.addItems(["500000", "250000", "1000000", "125000"])
        self.cmb_can_br.setCurrentText(str(self.cfg.conn.can_bitrate))
        self.ed_can_base = QLineEdit(hex(self.cfg.conn.can_base_id))
        self.ed_can_base.setFixedWidth(60)
        for lab, wid in (("Arayüz", self.cmb_can_if), ("Kanal", self.ed_can_ch),
                         ("Bit hızı", self.cmb_can_br), ("Taban ID", self.ed_can_base)):
            sl.addWidget(QLabel(lab))
            sl.addWidget(wid)
        sl.addStretch()
        self.conn_stack.addWidget(sw)
        # bq76PL455EVM doğrudan
        sw = QWidget()
        sl = QHBoxLayout(sw)
        sl.setContentsMargins(0, 0, 0, 0)
        self.cmb_bq_port = QComboBox()
        self.cmb_bq_port.setEditable(True)
        self.cmb_bq_port.setMinimumWidth(140)
        self.cmb_bq_port.setToolTip("FTDI TTL-232R kablosunun COM portu (EVM J3). "
                                    "Emülatör için: socket://localhost:7001")
        btn_ref2 = QPushButton("↻")
        btn_ref2.clicked.connect(self._refresh_ports)
        self.cmb_bq_baud = QComboBox()
        self.cmb_bq_baud.setEditable(True)
        self.cmb_bq_baud.addItems(["250000", "125000", "500000", "1000000"])
        self.cmb_bq_baud.setCurrentText(str(self.cfg.conn.bq_baud))
        self.chk_bq_init = QCheckBox("Cihazı yapılandır")
        self.chk_bq_init.setChecked(self.cfg.conn.bq_init)
        self.chk_bq_init.setToolTip("Adresleme, kanal seçimi ve örnekleme ayarlarını gönderir "
                                    "(TI SLVA617 örneğindeki değerler)")
        sl.addWidget(QLabel("Port"))
        sl.addWidget(self.cmb_bq_port)
        sl.addWidget(btn_ref2)
        sl.addWidget(QLabel("Baud"))
        sl.addWidget(self.cmb_bq_baud)
        sl.addWidget(self.chk_bq_init)
        lbl = QLabel("TMS570'siz, akım yok")
        lbl.setStyleSheet("color:#8b95a1")
        sl.addWidget(lbl)
        sl.addStretch()
        self.conn_stack.addWidget(sw)
        row.addWidget(self.conn_stack, 1)

        self.led = Led()
        row.addWidget(self.led)
        self.btn_connect = QPushButton("Bağlan")
        self.btn_connect.setObjectName("primary")
        self.btn_connect.setMinimumWidth(110)
        self.btn_connect.clicked.connect(self._toggle_connect)
        row.addWidget(self.btn_connect)
        row.addSpacing(16)
        self.btn_log = QPushButton("● CSV kaydı başlat")
        self.btn_log.setCheckable(True)
        self.btn_log.clicked.connect(self._toggle_log)
        row.addWidget(self.btn_log)
        btn_set = QPushButton("⚙ Ayarlar")
        btn_set.clicked.connect(self._open_settings)
        row.addWidget(btn_set)
        self._refresh_ports()
        self._transport_changed()
        return w

    def _build_tabs(self) -> QWidget:
        tabs = QTabWidget()
        self.tabs = tabs

        def mk_plot(ylabel: str, unit: str) -> pg.PlotWidget:
            pw = pg.PlotWidget()
            pw.showGrid(x=True, y=True, alpha=0.15)
            pw.setLabel("left", ylabel, units=unit)
            pw.setLabel("bottom", "Zaman", units="s")
            pw.addLegend(offset=(10, 5), colCount=8, labelTextColor="#e6e9ed")
            pw.getAxis("left").enableAutoSIPrefix(False)
            pw.getAxis("bottom").enableAutoSIPrefix(False)
            return pw

        # Zaman penceresi seçimi (sekme köşesinde)
        corner = QWidget()
        cl = QHBoxLayout(corner)
        cl.setContentsMargins(0, 0, 4, 0)
        cl.addWidget(QLabel("Pencere:"))
        self.cmb_window = QComboBox()
        for label, s in (("1 dk", 60), ("5 dk", 300), ("15 dk", 900), ("1 saat", 3600),
                         ("Tümü", 10 ** 9)):
            self.cmb_window.addItem(label, s)
        i = self.cmb_window.findData(self.cfg.plot_window_s)
        self.cmb_window.setCurrentIndex(i if i >= 0 else 1)
        self.cmb_window.currentIndexChanged.connect(lambda: setattr(self, "_plots_dirty", True))
        cl.addWidget(self.cmb_window)
        tabs.setCornerWidget(corner)

        self.plot_cells = mk_plot("Hücre gerilimi", "V")
        tabs.addTab(self.plot_cells, "Hücre gerilimleri")

        w = QWidget()
        wl = QVBoxLayout(w)
        wl.setContentsMargins(0, 0, 0, 0)
        self.plot_cur = mk_plot("Akım", "A")
        self.plot_packv = mk_plot("Paket gerilimi", "V")
        self.plot_packv.setXLink(self.plot_cur)
        self.curve_cur = self.plot_cur.plot(pen=pg.mkPen("#e8a23a", width=2), name="Akım")
        self.curve_packv = self.plot_packv.plot(pen=pg.mkPen("#5aa9e6", width=2), name="Paket")
        wl.addWidget(self.plot_cur)
        wl.addWidget(self.plot_packv)
        tabs.addTab(w, "Akım ve paket")

        self.plot_temps = mk_plot("Sıcaklık", "°C")
        tabs.addTab(self.plot_temps, "Sıcaklık")

        self.plot_soc = mk_plot("SoC", "%")
        self.plot_soc.setYRange(0, 100)
        self.curve_soc = self.plot_soc.plot(pen=pg.mkPen("#3fb68b", width=2), name="SoC")
        tabs.addTab(self.plot_soc, "SoC")

        tabs.addTab(self._build_soh_tab(), "SoH")
        tabs.currentChanged.connect(lambda i: self._refresh_soh() if i == 4 else None)

        self.event_log = QPlainTextEdit()
        self.event_log.setReadOnly(True)
        self.event_log.setMaximumBlockCount(5000)
        tabs.addTab(self.event_log, "Olay günlüğü")
        self.cell_curves: list = []
        self.temp_curves: list = []
        return tabs

    def _build_soh_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        left = QVBoxLayout()
        self.soh_table = QTableWidget(0, 5)
        self.soh_table.setHorizontalHeaderLabels(
            ["Hücre", "Kapasite", "Kapasite SoH", "İç direnç R0", "Direnç SoH"])
        self.soh_table.verticalHeader().setVisible(False)
        self.soh_table.verticalHeader().setDefaultSectionSize(21)
        self.soh_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.soh_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.soh_table.setSelectionMode(QTableWidget.NoSelection)
        left.addWidget(self.soh_table, 1)
        self.soh_info = QLabel("")
        self.soh_info.setWordWrap(True)
        self.soh_info.setStyleSheet("color:#8b95a1; font-size:11px")
        left.addWidget(self.soh_info)
        row = QHBoxLayout()
        b = QPushButton("SoH verisini sıfırla")
        b.setToolTip("Yeni bir paket takıldığında kullanın")
        b.clicked.connect(self._reset_soh)
        row.addWidget(b)
        row.addStretch()
        left.addLayout(row)
        lay.addLayout(left, 3)
        self.plot_soh = pg.PlotWidget()
        self.plot_soh.showGrid(y=True, alpha=0.15)
        self.plot_soh.setLabel("left", "SoH", units="%")
        self.plot_soh.setYRange(0, 128)
        self.plot_soh.addLegend(offset=(10, 5), labelTextColor="#e6e9ed")
        self.plot_soh.getAxis("left").enableAutoSIPrefix(False)
        self.bar_cap = pg.BarGraphItem(x=[], height=[], width=0.38, brush="#3fb68b", name="Kapasite SoH")
        self.bar_r = pg.BarGraphItem(x=[], height=[], width=0.38, brush="#5aa9e6", name="Direnç SoH")
        self.plot_soh.addItem(self.bar_cap)
        self.plot_soh.addItem(self.bar_r)
        self.soh_eol_line = self.plot_soh.plot([], [], pen=pg.mkPen("#e5534b", width=1.5, style=Qt.DashLine),
                                               name="Ömür sonu sınırı")
        lay.addWidget(self.plot_soh, 2)
        return w

    def _new_soh(self, n_cells: int) -> SohEstimator:
        c = self.cfg.cell
        return SohEstimator(n_cells, c.capacity_ah, c.r0_mohm / 1000.0, c.chemistry,
                            rest_time_s=c.soh_rest_s)

    def _reset_soh(self) -> None:
        self.soh = self._new_soh(self._n_cells)
        if self._soh_persist:
            self.soh.save()
        self._log("SoH verisi sıfırlandı.")
        self._refresh_soh()

    def _refresh_soh(self) -> None:
        e = self.soh
        L = self.cfg.limits
        tbl = self.soh_table
        tbl.setRowCount(e.n)

        def col(v):
            if v is None:
                return C_MUTED
            return C_FAULT if v < L.soh_warn else C_WARN if v < L.soh_warn + 10 else C_OK

        for i in range(e.n):
            sc, sr = e.soh_cap(i), e.soh_r(i)
            cells = [f"H{i + 1}",
                     "—" if e.cap_ah[i] is None else f"{e.cap_ah[i]:.3f} Ah",
                     "—" if sc is None else f"%{sc:.1f}",
                     "—" if e.r_ohm[i] is None else f"{e.r_ohm[i] * 1000:.1f} mΩ",
                     "—" if sr is None else f"%{sr:.1f}"]
            for c, txt in enumerate(cells):
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignCenter)
                if c == 2:
                    it.setForeground(col(sc))
                elif c == 4:
                    it.setForeground(col(sr))
                tbl.setItem(i, c, it)
        xs = list(range(1, e.n + 1))
        self.bar_cap.setOpts(x=[x - 0.2 for x in xs], height=[e.soh_cap(i) or 0 for i in range(e.n)])
        self.bar_r.setOpts(x=[x + 0.2 for x in xs], height=[e.soh_r(i) or 0 for i in range(e.n)])
        self.plot_soh.getAxis("bottom").setTicks([[(x, f"H{x}") for x in xs]])
        self.soh_eol_line.setData([0.4, e.n + 0.6], [L.soh_warn, L.soh_warn])
        rest = min(e.resting_s, e.rest_time_s)
        self.soh_info.setText(
            f"Kapasite: iki dinlenme noktası arasındaki Ah / hücrenin OCV'den bulunan ΔSoC'si "
            f"(en az %{e.min_dsoc:.0f}). Güncelleme sayısı: {e.cap_updates}. "
            f"Şu anki dinlenme: {rest:.0f}/{e.rest_time_s:.0f} s.  "
            f"Direnç: akım basamaklarında ΔV/ΔI, {e.r_samples} örnek. "
            f"Direnç SoH için ömür sonu = 2 x R0 nominal ({self.cfg.cell.r0_mohm:g} mΩ). "
            f"Eşdeğer tam döngü: {e.equivalent_cycles:.2f}. "
            f"Nominal kapasite {self.cfg.cell.capacity_ah:g} Ah (varsayım, Ayarlar'dan değiştirin).")

    def _build_balance_card(self) -> QWidget:
        c = Card("Hücre dengeleme")
        row = QHBoxLayout()
        self.chk_auto = QCheckBox("Otomatik dengeleme")
        self.chk_auto.setToolTip("Simülatör/TMS570: kararı MCU verir. bq doğrudan modda kararı PC verir.\n"
                                 "Gerçek donanıma bağlanınca güvenlik için kapalı başlar.")
        self.chk_auto.setChecked(True)
        self.spin_thr = QSpinBox()
        self.spin_thr.setRange(1, 200)
        self.spin_thr.setSuffix(" mV")
        self.spin_thr.setValue(int(self.cfg.cell.balance_threshold_mv))
        self.spin_thr.setToolTip("En düşük hücreden bu kadar yüksek olan hücreler dengelenir")
        row.addWidget(self.chk_auto)
        row.addWidget(self.spin_thr)
        c.lay.addLayout(row)
        self.chk_auto.toggled.connect(self._auto_balance_changed)
        lbl = QLabel("Manuel dengeleme (otomatik kapalıyken):")
        lbl.setStyleSheet("color:#8b95a1; font-size:11px")
        c.lay.addWidget(lbl)
        self.bal_grid = QGridLayout()
        self.bal_grid.setSpacing(4)
        c.lay.addLayout(self.bal_grid)
        self.bal_checks: List[QCheckBox] = []
        row2 = QHBoxLayout()
        b = QPushButton("Gönder")
        b.clicked.connect(self._send_manual_mask)
        row2.addWidget(b)
        b = QPushButton("Arızaları temizle")
        b.clicked.connect(lambda: self._send(P.CMD_CLEAR_FAULTS))
        row2.addWidget(b)
        b = QPushButton("Ping")
        b.clicked.connect(lambda: self._send(P.CMD_PING))
        row2.addWidget(b)
        c.lay.addLayout(row2)
        return c

    def _build_sim_card(self) -> QWidget:
        c = Card("Simülatör")
        g = QGridLayout()
        c.lay.addLayout(g)
        self.cmb_profile = QComboBox()
        for k, v in PROFILES.items():
            self.cmb_profile.addItem(v, k)
        self.cmb_profile.setCurrentIndex(self.cmb_profile.findData("pulse"))
        self.cmb_profile.currentIndexChanged.connect(self._sim_profile_changed)
        self.cmb_speed = QComboBox()
        for s in (1, 5, 10, 30, 60, 120):
            self.cmb_speed.addItem(f"{s}x", s)
        self.cmb_speed.currentIndexChanged.connect(self._sim_speed_changed)
        g.addWidget(QLabel("Profil"), 0, 0)
        g.addWidget(self.cmb_profile, 0, 1)
        g.addWidget(QLabel("Hız"), 1, 0)
        g.addWidget(self.cmb_speed, 1, 1)
        lbl = QLabel("Arıza enjeksiyonu:")
        lbl.setStyleSheet("color:#8b95a1; font-size:11px")
        c.lay.addWidget(lbl)
        fg = QGridLayout()
        fg.setSpacing(2)
        self.chk_f_heat = QCheckBox("H5 ısınma")
        self.chk_f_sensor = QCheckBox("T2 kopuk")
        self.chk_f_comm = QCheckBox("Haberleşme kesik")
        self.chk_f_leak = QCheckBox("H7 iç sızıntı")
        self.chk_f_adc = QCheckBox("Akım ADC hatası")
        for i, ch in enumerate((self.chk_f_heat, self.chk_f_sensor, self.chk_f_comm,
                                self.chk_f_leak, self.chk_f_adc)):
            ch.toggled.connect(self._sim_faults_changed)
            fg.addWidget(ch, i // 2, i % 2)
        c.lay.addLayout(fg)
        return c

    def _build_alarm_card(self) -> QWidget:
        c = Card("Aktif alarmlar")
        self.alarm_table = QTableWidget(0, 3)
        self.alarm_table.setHorizontalHeaderLabels(["Seviye", "Açıklama", "Süre"])
        self.alarm_table.verticalHeader().setVisible(False)
        self.alarm_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.alarm_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.alarm_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.alarm_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.alarm_table.setSelectionMode(QTableWidget.NoSelection)
        self.alarm_table.setWordWrap(True)
        c.lay.addWidget(self.alarm_table, 1)
        return c

    def _rebuild_dynamic(self, n_cells: int, n_temps: int) -> None:
        """Hücre/sensör sayısına bağlı parçaları yeniden oluştur."""
        self._n_cells, self._n_temps = n_cells, n_temps
        # Sıcaklık kutuları
        while self.temp_grid.count():
            it = self.temp_grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.temp_tiles = []
        cols = max(1, min(8, n_temps))
        for i in range(n_temps):
            t = TempTile(i)
            self.temp_tiles.append(t)
            self.temp_grid.addWidget(t, i // cols, i % cols)
        self.temp_card.setVisible(n_temps > 0)
        # Manuel dengeleme kutucukları
        while self.bal_grid.count():
            it = self.bal_grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.bal_checks = []
        for i in range(n_cells):
            ch = QCheckBox(f"H{i + 1}")
            ch.setEnabled(not self.chk_auto.isChecked())
            self.bal_checks.append(ch)
            self.bal_grid.addWidget(ch, i // 4, i % 4)
        # Grafik eğrileri
        for pw, attr, n, prefix in ((self.plot_cells, "cell_curves", n_cells, "H"),
                                    (self.plot_temps, "temp_curves", n_temps, "T")):
            for cv in getattr(self, attr):
                pw.removeItem(cv)
            curves = [pw.plot(pen=pg.mkPen(SERIES_COLORS[i % 16], width=1.6), name=f"{prefix}{i + 1}")
                      for i in range(n)]
            setattr(self, attr, curves)

    # ==================================================================
    # Bağlantı
    # ==================================================================
    def _transport_changed(self) -> None:
        kind = self.cmb_transport.currentData()
        self.conn_stack.setCurrentIndex({"simulator": 0, "serial": 1, "can": 2, "bq": 3}[kind])
        if hasattr(self, "sim_card"):
            self.sim_card.setVisible(kind == "simulator")

    def _refresh_ports(self) -> None:
        ports = list_serial_ports()
        for cmb, saved in ((self.cmb_port, self.cfg.conn.serial_port),
                           (getattr(self, "cmb_bq_port", None), self.cfg.conn.bq_port)):
            if cmb is None:
                continue
            cur = cmb.currentText() or saved
            cmb.clear()
            cmb.addItems(ports)
            if cmb is getattr(self, "cmb_bq_port", None) and (not cur or cur not in ports):
                # FTDI kablosunu otomatik seç
                ftdi = [p for p in ports if any(k in p.lower() for k in ("usbserial", "ftdi"))]
                if ftdi:
                    cur = ftdi[0]
            if cur:
                cmb.setCurrentText(cur)

    def _toggle_connect(self) -> None:
        if self.transport:
            self._disconnect()
        else:
            self._connect()

    def _connect(self) -> None:
        kind = self.cmb_transport.currentData()
        c = self.cfg.conn
        c.transport = kind
        try:
            if kind == "simulator":
                L = self.cfg.limits
                self.sim = SimMcu(self.cfg.cell.n_cells, self.cfg.cell.n_temps,
                                  self.cfg.cell.capacity_ah, self.cfg.cell.chemistry,
                                  v_max=L.cell_ov_warn, v_min=L.cell_uv_warn)
                self.sim.balance_thr_mv = self.spin_thr.value()
                self.sim.ot_cutoff_c = L.temp_ot_fault
                self.sim.set_profile(self.cmb_profile.currentData())
                self._sim_faults_changed()
                t: Transport = SimulatorTransport(self.sim, self.cmb_speed.currentData())
            elif kind == "bq":
                c.bq_port = self.cmb_bq_port.currentText().strip()
                c.bq_baud = int(self.cmb_bq_baud.currentText())
                c.bq_init = self.chk_bq_init.isChecked()
                t = BqDirectTransport(c.bq_port, c.bq_baud, self.cfg.cell.n_cells,
                                      self.cfg.cell.n_temps, init_device=c.bq_init,
                                      ntc=(c.bq_ntc_vref, c.bq_ntc_rpull, c.bq_ntc_r25, c.bq_ntc_beta),
                                      comp_uv_v=self.cfg.limits.cell_uv_fault,
                                      comp_ov_v=self.cfg.limits.cell_ov_fault)
            elif kind == "serial":
                c.serial_port = self.cmb_port.currentText().strip()
                c.serial_baud = int(self.cmb_baud.currentText())
                t = SerialTransport(c.serial_port, c.serial_baud)
            else:
                c.can_interface = self.cmb_can_if.currentText().strip()
                c.can_channel = self.ed_can_ch.text().strip()
                c.can_bitrate = int(self.cmb_can_br.currentText())
                c.can_base_id = int(self.ed_can_base.text(), 0)
                t = CanTransport(c.can_interface, c.can_channel, c.can_bitrate, c.can_base_id)
            t.open()
        except (TransportError, ValueError) as e:
            QMessageBox.warning(self, "Bağlantı hatası", str(e))
            self._log(f"Bağlantı hatası: {e}")
            return
        self.transport = t
        self._connected_at = time.time()
        self._mode_hint_shown = False
        self.cfg.save()
        self.soc_est = SocEstimator(self.cfg.cell.capacity_ah, self.cfg.cell.chemistry,
                                    r0_ohm=self.cfg.cell.r0_mohm / 1000)
        # SoH: gerçek donanımda dosyadan devam et, simülatörde her seferinde sıfırdan
        self.soh = self._new_soh(self.cfg.cell.n_cells)
        self._soh_persist = kind != "simulator"
        if self._soh_persist and self.soh.load():
            self._log(f"Kayıtlı SoH verisi yüklendi ({self.soh.cap_updates} kapasite güncellemesi)")
        self.last = None
        self.last_rx_host = time.time()
        self._last_seq = None
        self._lost_frames = 0
        self._clear_plots()
        self.btn_connect.setText("Bağlantıyı kes")
        self.btn_connect.setObjectName("danger")
        self.btn_connect.setStyle(self.btn_connect.style())
        self.cmb_transport.setEnabled(False)
        self.conn_stack.setEnabled(False)
        self._log(f"Bağlandı: {t.name}")
        if kind != "simulator":
            # Güvenlik: gerçek donanımda dengeleme kapalı başlar, kullanıcı açar
            self.chk_auto.blockSignals(True)
            self.chk_auto.setChecked(False)
            self.chk_auto.blockSignals(False)
            self._auto_balance_changed(False)
            self._log("Gerçek donanım: dengeleme kapalı başlatıldı, gerekirse elle açın.")

    def _disconnect(self, reason: str = "") -> None:
        if self.transport:
            self.transport.close()
        self._save_soh()
        self.transport = None
        self.btn_connect.setText("Bağlan")
        self.btn_connect.setObjectName("primary")
        self.btn_connect.setStyle(self.btn_connect.style())
        self.cmb_transport.setEnabled(True)
        self.conn_stack.setEnabled(True)
        self._log("Bağlantı kesildi" + (f": {reason}" if reason else ""))

    def _send(self, cmd: int, *args) -> None:
        if not self.transport:
            self._log("Komut gönderilemedi: bağlı değil")
            return
        try:
            self.transport.send_command(cmd, *args)
            self._log(f"→ Komut: {P.CMD_NAMES.get(cmd, cmd)} {args if args else ''}")
        except Exception as e:  # TransportError ve seri yazma hataları
            self._log(f"Komut hatası: {e}")

    def _auto_balance_changed(self, on: bool) -> None:
        for ch in self.bal_checks:
            ch.setEnabled(not on)
        self._send(P.CMD_SET_AUTO_BALANCE, on, self.spin_thr.value())

    def _send_manual_mask(self) -> None:
        mask = sum(1 << i for i, ch in enumerate(self.bal_checks) if ch.isChecked())
        if self.chk_auto.isChecked():
            self.chk_auto.setChecked(False)
        self._send(P.CMD_SET_BALANCE_MASK, mask)

    # --- simülatör kontrolleri ---
    def _sim_profile_changed(self) -> None:
        if self.sim:
            self.sim.set_profile(self.cmb_profile.currentData())

    def _sim_speed_changed(self) -> None:
        if isinstance(self.transport, SimulatorTransport):
            self.transport.speed = self.cmb_speed.currentData()

    def _sim_faults_changed(self) -> None:
        if not self.sim:
            return
        f = self.sim.faults
        f.overheat_cell = 5 if self.chk_f_heat.isChecked() else 0
        f.sensor_open = 2 if self.chk_f_sensor.isChecked() else 0
        f.comm_dropout = self.chk_f_comm.isChecked()
        f.leaky_cell = 7 if self.chk_f_leak.isChecked() else 0
        f.adc_error = self.chk_f_adc.isChecked()

    # ==================================================================
    # Veri akışı
    # ==================================================================
    def _poll(self) -> None:
        if not self.transport:
            return
        try:
            events = self.transport.poll()
        except TransportError as e:
            self._disconnect(str(e))
            return
        for kind, payload in events:
            if kind == "snapshot":
                self._on_snapshot(payload)
            elif kind == "text":
                self._log(f"MCU: {payload}")
            elif kind == "ack":
                cmd, res = payload
                self._log(f"← ACK {P.CMD_NAMES.get(cmd, cmd)}: {'tamam' if res == 0 else f'HATA ({res})'}")
        self._hint_wrong_mode()
        comm_lost = (time.time() - self.last_rx_host) > self.cfg.limits.comm_timeout_s
        if comm_lost:
            self._handle_alarms(None, True)

    def _hint_wrong_mode(self) -> None:
        """TMS570 seri modunda birkaç saniye geçerli çerçeve gelmezse yol göster."""
        t = self.transport
        if not isinstance(t, SerialTransport) or self.last is not None or self._mode_hint_shown:
            return
        if time.time() - self._connected_at < 4.0:
            return
        self._mode_hint_shown = True
        if t.bytes_rx == 0:
            self._log("İPUCU: 4 saniyedir porttan hiç bayt gelmedi. TMS570 bu porta veri "
                      "göndermiyor olabilir. EVM'e FTDI kabloyla doğrudan bağlıysanız "
                      "Bağlantı listesinden 'bq76PL455EVM doğrudan' modunu seçin.")
        else:
            self._log(f"İPUCU: {t.bytes_rx} bayt geldi ama hiçbiri BMS çerçevesi değil. Baud hızı "
                      "yanlış olabilir ya da cihaz başka bir protokol konuşuyor olabilir. EVM'e "
                      "doğrudan bağlıysanız 'bq76PL455EVM doğrudan' modunu seçin.")
        QMessageBox.information(self, "Veri gelmiyor", self.event_log.toPlainText().splitlines()[-1][10:])

    def _on_snapshot(self, s: Snapshot) -> None:
        now = time.time()
        s.host_time = now
        self._rx_times.append(now)
        if self._last_seq is not None:
            gap = (s.seq - self._last_seq - 1) & 0xFF
            if 0 < gap < 128:
                self._lost_frames += gap
        self._last_seq = s.seq
        if s.n_cells != self._n_cells or len(s.temps_c) != self._n_temps:
            self._log(f"Hücre/sensör sayısı değişti: {s.n_cells} hücre, {len(s.temps_c)} sensör")
            self._rebuild_dynamic(s.n_cells, len(s.temps_c))
            self._clear_plots()
        self.last = s
        self.last_rx_host = now

        est = self.soc_est.update(s)
        self.soh.update(s)
        if self.soh.last_event and self.soh.last_event != self._soh_last_event:
            self._soh_last_event = self.soh.last_event
            self._log("SoH: " + self.soh.last_event)
            self._save_soh()
        self.soc = s.mcu_soc if s.mcu_soc is not None else est

        # Zaman ekseni: MCU zamanı (simülatör hızlandırılsa da doğru)
        t_s = s.mcu_time_ms / 1000.0
        if self._last_mcu_s is not None and t_s < self._last_mcu_s:  # MCU reset
            self._t_offset += self._last_mcu_s
            self._log("MCU zamanı geri gitti (reset?)")
        self._last_mcu_s = t_s
        t = t_s + self._t_offset
        if self._t0 is None:
            self._t0 = t
        t -= self._t0
        self.buf_cells.add(t, s.cell_v)
        self.buf_temps.add(t, s.temps_c)
        self.buf_pack.add(t, [s.pack_v, s.current_a])
        self.buf_soc.add(t, [self.soc])
        self._plots_dirty = True

        self._handle_alarms(s, False)
        if self.logger.active:
            self.logger.write(s, self.soc, [a.text for a in self.alarms.active.values()],
                              self.soh.pack_soh_cap, self.soh.pack_soh_r)

    def _handle_alarms(self, s: Optional[Snapshot], comm_lost: bool) -> None:
        soh_cells = [self.soh.soh_cap(i) for i in range(self.soh.n)]
        raised, cleared = self.alarms.evaluate(s, comm_lost, soh_cells)
        for a in raised:
            self._log(f"[{LEVEL_NAMES[a.level].upper()}] {a.text}")
        for a in cleared:
            self._log(f"[KALKTI] {a.text}")
        if raised or cleared:
            self._refresh_alarm_table()

    # ==================================================================
    # Ekran güncelleme
    # ==================================================================
    def _refresh_ui(self) -> None:
        s = self.last
        connected = self.transport is not None
        worst = self.alarms.worst_level
        if not connected:
            self._set_banner("BAĞLI DEĞİL", C_MUTED)
            self.led.set(C_MUTED)
        elif s is None:
            self._set_banner("VERİ BEKLENİYOR", C_WARN)
            self.led.set(C_WARN)
        else:
            if worst >= FAULT:
                self._set_banner("ARIZA", C_FAULT)
            elif worst >= WARN:
                self._set_banner("UYARI", C_WARN)
            else:
                mode = "ŞARJ" if s.current_a > 0.05 else "DEŞARJ" if s.current_a < -0.05 else "BEKLEME"
                self._set_banner(f"NORMAL · {mode}", C_OK)
            self.led.set(C_FAULT if "comm" in self.alarms.active else C_OK)

        if s is not None:
            L = self.cfg.limits
            self.cell_bars.set_data(s.cell_v, s.balance_mask)
            for tile, t in zip(self.temp_tiles, s.temps_c):
                tile.set(t, L)
            self.t_pack.set(f"{s.pack_v:.2f}", f"{s.n_cells} hücre seri · ort. {s.pack_v / max(1, s.n_cells):.3f} V/hücre")
            i = s.current_a if abs(s.current_a) >= 0.005 else 0.0
            col = C_FAULT if (i >= L.charge_oc_fault or -i >= L.discharge_oc_fault) else \
                C_WARN if (i >= L.charge_oc_warn or -i >= L.discharge_oc_warn) else C_TEXT
            direction = "şarj" if i > 0.05 else "deşarj" if i < -0.05 else "akım yok"
            c_rate = abs(i) / max(1e-6, self.cfg.cell.capacity_ah)
            if s.status & (1 << 9):
                self.t_cur.set("—", "akım ölçülmüyor (bq doğrudan mod)")
                self.t_pow.set("—", "akım ölçülmüyor")
            else:
                self.t_cur.set(f"{i:+.2f}" if i else "0.00", f"{direction} · {c_rate:.2f}C", col)
                p_w = s.pack_v * i
                self.t_pow.set(f"{p_w:+.1f}" if abs(p_w) >= 0.05 else "0.0", "+ şarj / − deşarj")
            dcol = C_WARN if s.v_delta_mv >= L.imbalance_warn_mv else C_TEXT
            self.t_cells.set(f"{s.v_min:.3f} / {s.v_max:.3f}",
                             f"ΔV = {s.v_delta_mv:.0f} mV · dengelenen: {bin(s.balance_mask).count('1')} hücre", dcol)
            valid_t = [t for t in s.temps_c if not math.isnan(t)]
            if valid_t:
                tmax = max(valid_t)
                tcol = C_FAULT if tmax >= L.temp_ot_fault else C_WARN if tmax >= L.temp_ot_warn else C_TEXT
                n_open = len(s.temps_c) - len(valid_t)
                self.t_temp.set(f"{min(valid_t):.1f} / {tmax:.1f}",
                                f"{len(valid_t)} sensör" + (f" · {n_open} açık devre" if n_open else ""), tcol)
            else:
                self.t_temp.set("—", "sensör verisi yok")
            h = self.soh
            sc, sr = h.pack_soh_cap, h.pack_soh_r
            wk = h.weakest_cell()
            sub = (f"Direnç SoH {'—' if sr is None else f'%{sr:.0f}'}"
                   + (f" · en zayıf: H{wk}" if wk else "")
                   + f"\n{h.equivalent_cycles:.2f} eşdeğer tam döngü")
            if sc is None:
                self.t_soh.set("—", sub if sr is not None else "Ölçüm için dinlenme → şarj/deşarj → dinlenme gerekir")
            else:
                hc = C_FAULT if sc < L.soh_warn else C_WARN if sc < L.soh_warn + 10 else C_OK
                self.t_soh.set(f"{sc:.1f}", sub, hc)
            if self.tabs.currentIndex() == 4 and int(time.time() * 10) % 5 == 0:
                self._refresh_soh()
            label = "MCU hesabı" if s.mcu_soc is not None else "PC tahmini (Coulomb + OCV)"
            self.gauge.set(self.soc, label)
            e = self.soc_est
            self.lbl_ah.setText(f"Şarj: {e.ah_charged * 1000:.0f} mAh · Deşarj: {e.ah_discharged * 1000:.0f} mAh"
                                f"\nKalan ≈ {self.cfg.cell.capacity_ah * (self.soc or 0) / 100:.2f} Ah"
                                f" ({self.cfg.cell.chemistry}, {self.cfg.cell.capacity_ah:g} Ah varsayım)")
        # durum çubuğu
        if self.transport:
            rate = 0.0
            if len(self._rx_times) > 1:
                span = self._rx_times[-1] - self._rx_times[0]
                rate = (len(self._rx_times) - 1) / span if span > 0 else 0.0
            self.status_lbl.setText(self.transport.stats() + f"  kayıp: {self._lost_frames}")
            self.rate_lbl.setText(f"{rate:.1f} ölçüm/s")
        else:
            self.status_lbl.setText("Bağlı değil")
            self.rate_lbl.setText("")
        if self.logger.active:
            self.log_lbl.setText(f"Kayıt: {os.path.basename(self.logger.path)} ({self.logger.rows} satır)")
        # süre sütununu tazele
        if self.alarms.active and int(time.time() * 10) % 10 == 0:
            self._refresh_alarm_table()

    def _set_banner(self, text: str, color: QColor) -> None:
        if self.banner.text() != text:
            self.banner.setText(text)
            fg = "#15181c" if color in (C_OK, C_WARN) else "#ffffff"
            self.banner.setStyleSheet(f"background:{color.name()}; color:{fg}")

    def _refresh_alarm_table(self) -> None:
        items = sorted(self.alarms.active.values(), key=lambda a: (-a.level, a.since))
        tbl = self.alarm_table
        tbl.setRowCount(len(items))
        now = time.time()
        for r, a in enumerate(items):
            lvl = QTableWidgetItem(LEVEL_NAMES[a.level])
            lvl.setForeground(LEVEL_COLORS[a.level])
            tbl.setItem(r, 0, lvl)
            tbl.setItem(r, 1, QTableWidgetItem(a.text))
            secs = int(now - a.since)
            tbl.setItem(r, 2, QTableWidgetItem(f"{secs // 60}:{secs % 60:02d}"))
        tbl.resizeRowsToContents()

    def _refresh_plots(self) -> None:
        if not self._plots_dirty:
            return
        self._plots_dirty = False
        win = self.cmb_window.currentData()
        t, ys = self.buf_cells.arrays(win)
        for cv, y in zip(self.cell_curves, ys):
            cv.setData(t, y)
        t, ys = self.buf_temps.arrays(win)
        for cv, y in zip(self.temp_curves, ys):
            cv.setData(t, y, connect="finite")
        t, ys = self.buf_pack.arrays(win)
        if ys:
            self.curve_packv.setData(t, ys[0])
            self.curve_cur.setData(t, ys[1])
        t, ys = self.buf_soc.arrays(win)
        if ys:
            self.curve_soc.setData(t, ys[0])

    def _clear_plots(self) -> None:
        for b in (self.buf_cells, self.buf_temps, self.buf_pack, self.buf_soc):
            b.reset(0)
        self._t0 = None
        self._t_offset = 0.0
        self._last_mcu_s = None
        self._plots_dirty = True

    # ==================================================================
    # Kayıt, ayarlar, günlük
    # ==================================================================
    def _toggle_log(self, on: bool) -> None:
        if on:
            try:
                path = self.logger.start(self.cfg.log_dir, self._n_cells, self._n_temps)
            except OSError as e:
                QMessageBox.warning(self, "Kayıt hatası", str(e))
                self.btn_log.setChecked(False)
                return
            self.btn_log.setText("■ Kaydı durdur")
            self._log(f"CSV kaydı başladı: {path}")
        else:
            rows = self.logger.rows
            path = self.logger.path
            self.logger.stop()
            self.btn_log.setText("● CSV kaydı başlat")
            self.log_lbl.setText("Kayıt: kapalı")
            self._log(f"CSV kaydı durdu ({rows} satır): {path}")

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.cfg, self)
        if not dlg.exec():
            return
        new = dlg.cfg
        # Limit nesneleri widget'larla paylaşılıyor: yerinde güncelle
        for f in fields(new.limits):
            setattr(self.cfg.limits, f.name, getattr(new.limits, f.name))
        for f in fields(new.cell):
            setattr(self.cfg.cell, f.name, getattr(new.cell, f.name))
        for k in ("bq_ntc_vref", "bq_ntc_rpull", "bq_ntc_r25", "bq_ntc_beta"):
            setattr(self.cfg.conn, k, getattr(new.conn, k))
        self.soc_est.capacity_ah = self.cfg.cell.capacity_ah
        self.soc_est.chemistry = self.cfg.cell.chemistry
        self.soc_est.r0_ohm = self.cfg.cell.r0_mohm / 1000
        self.soh.nominal_ah = self.cfg.cell.capacity_ah
        self.soh.r0_nominal = self.cfg.cell.r0_mohm / 1000
        self.soh.chemistry = self.cfg.cell.chemistry
        self.soh.rest_time_s = self.cfg.cell.soh_rest_s
        self._refresh_soh()
        self.spin_thr.setValue(int(self.cfg.cell.balance_threshold_mv))
        if not self.transport:
            self._rebuild_dynamic(self.cfg.cell.n_cells, self.cfg.cell.n_temps)
        self.cfg.save()
        self.cell_bars.update()
        self._log("Ayarlar kaydedildi.")

    def _log(self, text: str) -> None:
        ts = dt.datetime.now().strftime("%H:%M:%S")
        self.event_log.appendPlainText(f"{ts}  {text}")

    def _about(self) -> None:
        QMessageBox.about(self, "Hakkında",
                          f"<b>BMS İzleme Arayüzü v{__version__}</b><br>"
                          "8 seri Li-ion hücre · TI bq76PL455EVM · LAUNCHXL-TMS57004 · "
                          "şönt akım kartı (INA296 + LTC2484)<br><br>"
                          "Protokol: docs/PROTOKOL.md · Firmware örneği: firmware/")

    def _save_soh(self) -> None:
        if self._soh_persist:
            try:
                self.soh.save()
            except OSError as e:
                self._log(f"SoH kaydedilemedi: {e}")

    def closeEvent(self, ev) -> None:
        self.logger.stop()
        self._save_soh()
        if self.transport:
            self.transport.close()
        self.cfg.plot_window_s = int(min(self.cmb_window.currentData(), 10 ** 9))
        self.cfg.save()
        super().closeEvent(ev)
