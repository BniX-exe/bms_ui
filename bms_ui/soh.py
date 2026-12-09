"""Sağlık durumu (SoH) tahmini, hücre başına ve paket için.

İki gösterge birlikte hesaplanır:

1) Kapasite SoH (asıl SoH tanımı)
   Akım uzun süre ~0 kalınca (dinlenme) hücre gerilimi OCV'ye yaklaşır ve
   OCV tablosundan hücrenin SoC'si okunabilir. İki dinlenme noktası arasında
   sayılan Ah ile her hücrenin SoC değişimi karşılaştırılır:
       C_hücre = |ΔAh| / (|ΔSoC_hücre| / 100)
       SoH_kap = C_hücre / C_nominal * 100
   Seri hücrelerden aynı akım geçtiği için her hücre için ayrı kapasite
   bulunur. ΔSoC en az min_dsoc (varsayılan %25) olmalıdır. Döngü cihazıyla
   tam şarj -> dinlenme -> tam deşarj -> dinlenme yapmak en iyi sonucu verir.
   Not: LFP'de OCV eğrisi çok düz olduğu için bu yöntem zayıftır.

2) Direnç SoH
   Akımda ani basamak olduğunda (|ΔI| büyük, örnekleme aralığı kısa)
       R0 = ΔV_hücre / ΔI
   ölçülür ve yumuşatılır. Yaygın ömür sonu (EOL) kabulü R = 2 x R_yeni:
       SoH_R = (2*R_yeni - R) / R_yeni * 100   (0-100 arasında sınırlanır)

Paketin SoH'u en zayıf hücreye göre (minimum) verilir. Eşdeğer tam döngü
sayısı = toplam deşarj Ah / nominal kapasite.
"""
from __future__ import annotations

import json
import os
import time
from typing import List, Optional

from .config import OCV_TABLES, ocv_to_soc
from .model import Snapshot

SOH_PATH = os.path.join(os.path.expanduser("~"), ".bms_ui", "soh.json")


class SohEstimator:
    def __init__(self, n_cells: int, nominal_ah: float, r0_nominal_ohm: float, chemistry: str,
                 rest_current_a: float = 0.05, rest_time_s: float = 120.0,
                 min_dsoc: float = 25.0, max_step_dt_s: float = 1.0) -> None:
        self.n = n_cells
        self.nominal_ah = nominal_ah
        self.r0_nominal = r0_nominal_ohm
        self.chemistry = chemistry
        self.rest_current_a = rest_current_a
        self.rest_time_s = rest_time_s
        self.min_dsoc = min_dsoc
        self.max_step_dt_s = max_step_dt_s
        self.cap_ah: List[Optional[float]] = [None] * n_cells
        self.r_ohm: List[Optional[float]] = [None] * n_cells
        self.r_samples = 0
        self.cap_updates = 0
        self.ah_discharged_total = 0.0
        self.last_cap_update: Optional[float] = None
        self.last_event = ""
        # çalışma durumu
        self._ah = 0.0
        self._rest_s = 0.0
        self._anchor: Optional[tuple] = None   # (soc listesi, Ah sayacı)
        self._prev: Optional[Snapshot] = None

    # ------------------------------------------------------------------
    def update(self, s: Snapshot) -> None:
        if len(s.cell_v) != self.n:
            self.__init__(len(s.cell_v), self.nominal_ah, self.r0_nominal, self.chemistry,
                          self.rest_current_a, self.rest_time_s, self.min_dsoc, self.max_step_dt_s)
        p = self._prev
        self._prev = s
        if p is None:
            return
        dt = (s.mcu_time_ms - p.mcu_time_ms) / 1000.0
        if dt <= 0 or dt > 30:          # reset veya kopukluk: dinlenme sayacını sıfırla
            self._rest_s = 0.0
            self._anchor = None
            return
        dah = s.current_a * dt / 3600.0
        self._ah += dah
        if dah < 0:
            self.ah_discharged_total -= dah

        # --- direnç: akım basamağı ---
        di = s.current_a - p.current_a
        if dt <= self.max_step_dt_s and abs(di) >= max(0.3, 0.2 * self.nominal_ah):
            for i in range(self.n):
                r = (s.cell_v[i] - p.cell_v[i]) / di
                if 0.0 < r < 0.5:
                    old = self.r_ohm[i]
                    self.r_ohm[i] = r if old is None else old + 0.15 * (r - old)
            self.r_samples += 1

        # --- kapasite: dinlenme noktaları ---
        if abs(s.current_a) < self.rest_current_a:
            self._rest_s += dt
        else:
            self._rest_s = 0.0
        if self._rest_s >= self.rest_time_s:
            table = OCV_TABLES.get(self.chemistry, OCV_TABLES["NMC"])
            v_lo, v_hi = table[0][1], table[-1][1]
            socs = [ocv_to_soc(v, self.chemistry) if v_lo < v < v_hi else None for v in s.cell_v]
            if self._anchor is not None:
                a_socs, a_ah = self._anchor
                d_ah = self._ah - a_ah
                updated = False
                for i in range(self.n):
                    if socs[i] is None or a_socs[i] is None:
                        continue
                    dsoc = socs[i] - a_socs[i]
                    if abs(dsoc) >= self.min_dsoc and d_ah * dsoc > 0:
                        c = abs(d_ah) / (abs(dsoc) / 100.0)
                        old = self.cap_ah[i]
                        self.cap_ah[i] = c if old is None else old + 0.5 * (c - old)
                        updated = True
                if updated:
                    self.cap_updates += 1
                    self.last_cap_update = time.time()
                    self.last_event = (f"Kapasite güncellendi: ΔAh = {abs(d_ah):.3f} Ah, "
                                       f"en zayıf hücre {self.weakest_cell() or '-'}")
            self._anchor = (socs, self._ah)

    # ------------------------------------------------------------------
    def soh_cap(self, i: int) -> Optional[float]:
        c = self.cap_ah[i]
        return None if c is None else max(0.0, min(120.0, c / self.nominal_ah * 100.0))

    def soh_r(self, i: int) -> Optional[float]:
        r = self.r_ohm[i]
        if r is None or self.r0_nominal <= 0:
            return None
        return max(0.0, min(100.0, (2 * self.r0_nominal - r) / self.r0_nominal * 100.0))

    @property
    def pack_soh_cap(self) -> Optional[float]:
        vals = [v for v in (self.soh_cap(i) for i in range(self.n)) if v is not None]
        return min(vals) if vals else None

    @property
    def pack_soh_r(self) -> Optional[float]:
        vals = [v for v in (self.soh_r(i) for i in range(self.n)) if v is not None]
        return min(vals) if vals else None

    @property
    def equivalent_cycles(self) -> float:
        return self.ah_discharged_total / self.nominal_ah if self.nominal_ah > 0 else 0.0

    @property
    def resting_s(self) -> float:
        return self._rest_s

    def weakest_cell(self) -> Optional[int]:
        vals = [(self.soh_cap(i), i) for i in range(self.n) if self.soh_cap(i) is not None]
        if not vals:
            vals = [(self.soh_r(i), i) for i in range(self.n) if self.soh_r(i) is not None]
        return (min(vals)[1] + 1) if vals else None

    # ------------------------------------------------------------------
    def to_dict(self) -> dict:
        return dict(n=self.n, nominal_ah=self.nominal_ah, r0_nominal=self.r0_nominal,
                    cap_ah=self.cap_ah, r_ohm=self.r_ohm, r_samples=self.r_samples,
                    cap_updates=self.cap_updates, ah_discharged_total=self.ah_discharged_total,
                    last_cap_update=self.last_cap_update)

    def load_dict(self, d: dict) -> None:
        if d.get("n") != self.n:
            return
        self.cap_ah = list(d.get("cap_ah", self.cap_ah))
        self.r_ohm = list(d.get("r_ohm", self.r_ohm))
        self.r_samples = int(d.get("r_samples", 0))
        self.cap_updates = int(d.get("cap_updates", 0))
        self.ah_discharged_total = float(d.get("ah_discharged_total", 0.0))
        self.last_cap_update = d.get("last_cap_update")

    def save(self, path: str = SOH_PATH) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)

    def load(self, path: str = SOH_PATH) -> bool:
        try:
            with open(path, encoding="utf-8") as f:
                self.load_dict(json.load(f))
            return True
        except (OSError, ValueError):
            return False
