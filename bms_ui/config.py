"""Ayarlar: hücre kimyası, limitler, bağlantı. JSON dosyasında saklanır.

VARSAYIM: Hücre modeli/kimyası henüz bilinmiyor. Varsayılan olarak genel
bir NMC 18650 (2.5 Ah, 3.0-4.2 V) seçildi. Gerçek hücrenin veri sayfası
gelince Ayarlar penceresinden veya config.json'dan değiştirin.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Tuple

CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".bms_ui", "config.json")

# Açık devre gerilimi (OCV) - SoC tablosu, (SoC %, V). Tipik değerlerdir,
# gerçek hücre için ölçülmüş tabloyla değiştirilmelidir.
OCV_TABLES: Dict[str, List[Tuple[float, float]]] = {
    "NMC": [(0, 3.00), (5, 3.30), (10, 3.45), (20, 3.55), (30, 3.62), (40, 3.68),
            (50, 3.74), (60, 3.82), (70, 3.90), (80, 3.98), (90, 4.08), (100, 4.20)],
    "NCA": [(0, 2.90), (5, 3.25), (10, 3.40), (20, 3.50), (30, 3.58), (40, 3.65),
            (50, 3.72), (60, 3.80), (70, 3.89), (80, 3.97), (90, 4.07), (100, 4.20)],
    "LFP": [(0, 2.50), (5, 3.00), (10, 3.20), (20, 3.25), (30, 3.28), (40, 3.30),
            (50, 3.31), (60, 3.32), (70, 3.33), (80, 3.34), (90, 3.36), (100, 3.60)],
}


@dataclass
class Limits:
    # Hücre gerilimi [V]
    cell_ov_fault: float = 4.25
    cell_ov_warn: float = 4.20
    cell_uv_warn: float = 3.00
    cell_uv_fault: float = 2.80
    # Hücreler arası fark [mV]
    imbalance_warn_mv: float = 50.0
    # Sıcaklık [°C]
    temp_ot_fault: float = 60.0
    temp_ot_warn: float = 50.0
    temp_ut_warn: float = 5.0      # bunun altında şarj önerilmez
    temp_ut_fault: float = -20.0
    # Akım [A] (+ şarj, - deşarj)
    charge_oc_warn: float = 2.5
    charge_oc_fault: float = 5.0
    discharge_oc_warn: float = 10.0
    discharge_oc_fault: float = 20.0
    # Haberleşme
    comm_timeout_s: float = 2.0
    # Sağlık durumu: bu değerin altı ömür sonu kabul edilir
    soh_warn: float = 80.0


@dataclass
class CellConfig:
    chemistry: str = "NMC"
    capacity_ah: float = 2.5
    r0_mohm: float = 30.0          # hücre iç direnci (SoC tahmininde IR düzeltmesi)
    n_cells: int = 8
    n_temps: int = 8               # EVM J2: AUX0-AUX7, hücre başına bir NTC
    balance_threshold_mv: float = 10.0
    soh_rest_s: float = 120.0      # SoH için OCV okumadan önce gereken dinlenme süresi


CHEMISTRY_PRESETS = {
    "NMC": dict(limits=Limits(), cell=dict(capacity_ah=2.5)),
    "NCA": dict(limits=Limits(cell_ov_fault=4.25, cell_ov_warn=4.20, cell_uv_warn=2.90,
                              cell_uv_fault=2.60), cell=dict(capacity_ah=3.0)),
    "LFP": dict(limits=Limits(cell_ov_fault=3.70, cell_ov_warn=3.65, cell_uv_warn=2.60,
                              cell_uv_fault=2.40, imbalance_warn_mv=30.0),
                cell=dict(capacity_ah=1.5)),
}


@dataclass
class ConnectionConfig:
    transport: str = "bq"             # simulator | serial | can | bq
    serial_port: str = ""
    serial_baud: int = 115200
    can_interface: str = "pcan"       # pcan | slcan | socketcan | kvaser | ixxat | virtual
    can_channel: str = "PCAN_USBBUS1"
    can_bitrate: int = 500000
    can_base_id: int = 0x100
    # bq76PL455EVM doğrudan mod (FTDI kablo, EVM J3)
    bq_port: str = ""
    bq_baud: int = 250000
    bq_init: bool = True
    # AUX termistör bölücüsü: üst direnç EVM'de VP1'e bağlı 10 kΩ (SLUUBA7A 5.2.4).
    # Vref = bu EVM'de ölçülen VP1 (4.972 V, 2026-12-09; normali 5.3 V, kart düzelirse değiştirin).
    # NTC: Murata NXFT15XH103FA2B100, 10 kΩ, B25/50 = 3380 K.
    bq_ntc_vref: float = 4.97
    bq_ntc_rpull: float = 10000.0
    bq_ntc_r25: float = 10000.0
    bq_ntc_beta: float = 3380.0


@dataclass
class AppConfig:
    cell: CellConfig = field(default_factory=CellConfig)
    limits: Limits = field(default_factory=Limits)
    conn: ConnectionConfig = field(default_factory=ConnectionConfig)
    plot_window_s: int = 300
    config_version: int = 2
    log_dir: str = os.path.join(os.path.expanduser("~"), "BMS_Kayitlar")

    # ---- dosya işlemleri ----
    def save(self, path: str = CONFIG_PATH) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, indent=2, ensure_ascii=False)

    @classmethod
    def load(cls, path: str = CONFIG_PATH) -> "AppConfig":
        cfg = cls()
        if not os.path.exists(path):
            return cfg
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return cfg
        for name, sub in (("cell", cfg.cell), ("limits", cfg.limits), ("conn", cfg.conn)):
            for k, v in d.get(name, {}).items():
                if hasattr(sub, k):
                    setattr(sub, k, type(getattr(sub, k))(v))
        cfg.plot_window_s = int(d.get("plot_window_s", cfg.plot_window_s))
        if int(d.get("config_version", 1)) < 2:
            # v0.3.1 öncesi: "Seri port" modu EVM için yanlışlıkla seçiliyordu -> bq doğrudan
            if cfg.conn.transport in ("serial", "simulator"):
                if not cfg.conn.bq_port:
                    cfg.conn.bq_port = cfg.conn.serial_port
                cfg.conn.transport = "bq"
        cfg.config_version = 2
        cfg.log_dir = d.get("log_dir", cfg.log_dir)
        return cfg


def ocv_to_soc(v: float, chemistry: str) -> float:
    table = OCV_TABLES.get(chemistry, OCV_TABLES["NMC"])
    if v <= table[0][1]:
        return 0.0
    if v >= table[-1][1]:
        return 100.0
    for (s0, v0), (s1, v1) in zip(table, table[1:]):
        if v0 <= v <= v1:
            return s0 + (s1 - s0) * (v - v0) / (v1 - v0)
    return 0.0


def soc_to_ocv(soc: float, chemistry: str) -> float:
    table = OCV_TABLES.get(chemistry, OCV_TABLES["NMC"])
    soc = max(0.0, min(100.0, soc))
    for (s0, v0), (s1, v1) in zip(table, table[1:]):
        if s0 <= soc <= s1:
            return v0 + (v1 - v0) * (soc - s0) / (s1 - s0)
    return table[-1][1]
