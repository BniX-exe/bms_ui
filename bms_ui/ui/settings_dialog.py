"""Ayarlar penceresi: hücre kimyası, kapasite, limitler."""
from __future__ import annotations

import copy
from dataclasses import fields

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QGridLayout, QGroupBox, QLabel, QSpinBox,
                               QVBoxLayout, QHBoxLayout, QPushButton)

from ..config import CHEMISTRY_PRESETS, AppConfig, Limits

LIMIT_LABELS = {
    "cell_ov_fault": ("Hücre aşırı gerilim – arıza", "V", 2.0, 5.0, 0.01),
    "cell_ov_warn": ("Hücre yüksek gerilim – uyarı", "V", 2.0, 5.0, 0.01),
    "cell_uv_warn": ("Hücre düşük gerilim – uyarı", "V", 1.5, 4.0, 0.01),
    "cell_uv_fault": ("Hücre düşük gerilim – arıza", "V", 1.5, 4.0, 0.01),
    "imbalance_warn_mv": ("Dengesizlik uyarısı (ΔV)", "mV", 1, 1000, 1),
    "temp_ot_fault": ("Aşırı sıcaklık – arıza", "°C", -40, 120, 0.5),
    "temp_ot_warn": ("Yüksek sıcaklık – uyarı", "°C", -40, 120, 0.5),
    "temp_ut_warn": ("Düşük sıcaklıkta şarj – uyarı", "°C", -40, 60, 0.5),
    "temp_ut_fault": ("Çok düşük sıcaklık – arıza", "°C", -60, 40, 0.5),
    "charge_oc_warn": ("Şarj akımı – uyarı", "A", 0, 500, 0.1),
    "charge_oc_fault": ("Şarj akımı – arıza", "A", 0, 500, 0.1),
    "discharge_oc_warn": ("Deşarj akımı – uyarı", "A", 0, 500, 0.1),
    "discharge_oc_fault": ("Deşarj akımı – arıza", "A", 0, 500, 0.1),
    "comm_timeout_s": ("Haberleşme zaman aşımı", "s", 0.2, 60, 0.1),
    "soh_warn": ("SoH ömür sonu sınırı", "%", 50, 100, 1),
}


class SettingsDialog(QDialog):
    def __init__(self, cfg: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ayarlar – hücre ve limitler")
        self.cfg = copy.deepcopy(cfg)
        lay = QVBoxLayout(self)

        note = QLabel("Hücre modeli henüz kesinleşmediği için değerler varsayımdır. "
                      "Hücrenin veri sayfasına göre güncelleyin.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#e8a23a")
        lay.addWidget(note)

        g1 = QGroupBox("Hücre / paket")
        f1 = QFormLayout(g1)
        self.chem = QComboBox()
        self.chem.addItems(list(CHEMISTRY_PRESETS))
        self.chem.setCurrentText(self.cfg.cell.chemistry)
        btn_preset = QPushButton("Kimya varsayılanlarını yükle")
        btn_preset.clicked.connect(self._load_preset)
        row = QHBoxLayout()
        row.addWidget(self.chem)
        row.addWidget(btn_preset)
        f1.addRow("Kimya", row)
        self.cap = QDoubleSpinBox()
        self.cap.setRange(0.1, 500)
        self.cap.setDecimals(2)
        self.cap.setSuffix(" Ah")
        self.cap.setValue(self.cfg.cell.capacity_ah)
        f1.addRow("Hücre kapasitesi", self.cap)
        self.r0 = QDoubleSpinBox()
        self.r0.setRange(0, 1000)
        self.r0.setDecimals(1)
        self.r0.setSuffix(" mΩ")
        self.r0.setValue(self.cfg.cell.r0_mohm)
        f1.addRow("Hücre iç direnci (R0)", self.r0)
        self.ncell = QSpinBox()
        self.ncell.setRange(1, 16)
        self.ncell.setValue(self.cfg.cell.n_cells)
        f1.addRow("Seri hücre sayısı", self.ncell)
        self.ntemp = QSpinBox()
        self.ntemp.setRange(0, 16)
        self.ntemp.setValue(self.cfg.cell.n_temps)
        f1.addRow("Sıcaklık sensörü sayısı", self.ntemp)
        self.bthr = QDoubleSpinBox()
        self.bthr.setRange(1, 200)
        self.bthr.setSuffix(" mV")
        self.bthr.setValue(self.cfg.cell.balance_threshold_mv)
        f1.addRow("Dengeleme eşiği", self.bthr)
        self.rest = QDoubleSpinBox()
        self.rest.setRange(10, 7200)
        self.rest.setDecimals(0)
        self.rest.setSuffix(" s")
        self.rest.setValue(self.cfg.cell.soh_rest_s)
        self.rest.setToolTip("Kapasite (SoH) ölçümünde OCV okunmadan önce akımın ~0 kalması gereken süre. "
                             "Gerçek hücrelerde 30-60 dk daha doğru sonuç verir.")
        f1.addRow("SoH dinlenme süresi", self.rest)
        lay.addWidget(g1)

        g2 = QGroupBox("Limitler")
        grid = QGridLayout(g2)
        self.spins = {}
        for idx, f in enumerate(fields(Limits)):
            label, unit, lo, hi, step = LIMIT_LABELS[f.name]
            sp = QDoubleSpinBox()
            sp.setRange(lo, hi)
            sp.setSingleStep(step)
            sp.setDecimals(2 if step < 0.1 else 1 if step < 1 else 0)
            sp.setSuffix(f" {unit}")
            sp.setValue(getattr(self.cfg.limits, f.name))
            self.spins[f.name] = sp
            r, c = idx % 8, (idx // 8) * 2
            grid.addWidget(QLabel(label), r, c)
            grid.addWidget(sp, r, c + 1)
        lay.addWidget(g2)

        g3 = QGroupBox("bq76PL455EVM doğrudan mod: AUX termistör bölücüsü (EVM şemasından doğrulayın)")
        f3 = QFormLayout(g3)
        self.ntc = {}
        for key, label, suffix, lo, hi, dec in (
            ("bq_ntc_vref", "Bölücü besleme gerilimi", " V", 0.5, 6.0, 2),
            ("bq_ntc_rpull", "Üst (pull-up) direnç", " Ω", 100, 1e6, 0),
            ("bq_ntc_r25", "NTC direnci (25 °C)", " Ω", 100, 1e6, 0),
            ("bq_ntc_beta", "NTC Beta", " K", 1000, 10000, 0),
        ):
            sp = QDoubleSpinBox()
            sp.setRange(lo, hi)
            sp.setDecimals(dec)
            sp.setSuffix(suffix)
            sp.setValue(getattr(self.cfg.conn, key))
            self.ntc[key] = sp
            f3.addRow(label, sp)
        lay.addWidget(g3)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Kaydet")
        bb.button(QDialogButtonBox.Cancel).setText("Vazgeç")
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _load_preset(self) -> None:
        pre = CHEMISTRY_PRESETS[self.chem.currentText()]
        for name, sp in self.spins.items():
            sp.setValue(getattr(pre["limits"], name))
        self.cap.setValue(pre["cell"].get("capacity_ah", self.cap.value()))

    def _accept(self) -> None:
        self.cfg.cell.chemistry = self.chem.currentText()
        self.cfg.cell.capacity_ah = self.cap.value()
        self.cfg.cell.r0_mohm = self.r0.value()
        self.cfg.cell.n_cells = self.ncell.value()
        self.cfg.cell.n_temps = self.ntemp.value()
        self.cfg.cell.balance_threshold_mv = self.bthr.value()
        self.cfg.cell.soh_rest_s = self.rest.value()
        for name, sp in self.spins.items():
            setattr(self.cfg.limits, name, sp.value())
        for name, sp in self.ntc.items():
            setattr(self.cfg.conn, name, sp.value())
        self.accept()
