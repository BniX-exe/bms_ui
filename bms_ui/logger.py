"""CSV veri kaydı. Excel/Python/MATLAB ile doğrudan açılabilir."""
from __future__ import annotations

import csv
import datetime as dt
import math
import os
from typing import Iterable, Optional

from .model import Snapshot


class CsvLogger:
    def __init__(self) -> None:
        self._f = None
        self._w = None
        self.path: Optional[str] = None
        self.rows = 0
        self._n_cells = 0
        self._n_temps = 0

    @property
    def active(self) -> bool:
        return self._f is not None

    def start(self, directory: str, n_cells: int, n_temps: int, prefix: str = "bms") -> str:
        self.stop()
        os.makedirs(directory, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        self.path = os.path.join(directory, f"{prefix}_{stamp}.csv")
        # utf-8-sig: Excel Türkçe karakterleri doğru göstersin
        self._f = open(self.path, "w", newline="", encoding="utf-8-sig")
        self._w = csv.writer(self._f, delimiter=";")
        self._n_cells, self._n_temps = n_cells, n_temps
        header = ["tarih_saat", "mcu_ms", "seq", "paket_V", "akim_A", "soc_yuzde"]
        header += [f"hucre{i + 1}_V" for i in range(n_cells)]
        header += [f"T{i + 1}_C" for i in range(n_temps)]
        header += ["dV_mV", "dengeleme_maskesi", "durum", "soh_kapasite_yuzde", "soh_direnc_yuzde",
                   "aktif_alarmlar"]
        self._w.writerow(header)
        self.rows = 0
        return self.path

    def write(self, s: Snapshot, soc: Optional[float], alarms: Iterable[str],
              soh_cap: Optional[float] = None, soh_r: Optional[float] = None) -> None:
        if not self._w:
            return
        ts = dt.datetime.fromtimestamp(s.host_time).isoformat(timespec="milliseconds")
        cells = (list(s.cell_v) + [math.nan] * self._n_cells)[: self._n_cells]
        temps = (list(s.temps_c) + [math.nan] * self._n_temps)[: self._n_temps]
        row = [ts, s.mcu_time_ms, s.seq, f"{s.pack_v:.3f}", f"{s.current_a:.3f}",
               "" if soc is None else f"{soc:.2f}"]
        row += [f"{v:.4f}" for v in cells]
        row += ["" if math.isnan(t) else f"{t:.1f}" for t in temps]
        row += [f"{s.v_delta_mv:.1f}", f"0x{s.balance_mask:04X}", f"0x{s.status:04X}",
                "" if soh_cap is None else f"{soh_cap:.1f}", "" if soh_r is None else f"{soh_r:.1f}",
                " | ".join(alarms)]
        self._w.writerow(row)
        self.rows += 1
        if self.rows % 20 == 0:
            self._f.flush()

    def stop(self) -> None:
        if self._f:
            self._f.close()
        self._f = None
        self._w = None
