"""Limit kontrolü ve alarm yönetimi."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

from .config import Limits
from .model import Snapshot

INFO, WARN, FAULT = 0, 1, 2
LEVEL_NAMES = {INFO: "Bilgi", WARN: "Uyarı", FAULT: "Arıza"}

# MCU status bitlerinin seviyeleri (model.STATUS_BITS ile aynı numaralar)
STATUS_LEVELS = {0: FAULT, 1: FAULT, 2: FAULT, 3: FAULT, 4: WARN, 5: FAULT,
                 6: INFO, 7: INFO, 8: INFO, 9: INFO, 15: WARN}


@dataclass
class Alarm:
    key: str          # benzersiz anahtar (ör. "ov_3")
    level: int
    text: str
    since: float      # ilk görüldüğü an (time.time())


class AlarmManager:
    """Her ölçümde aktif alarm kümesini hesaplar, yeni/kalkan alarmları bildirir."""

    def __init__(self, limits: Limits, raise_count: int = 2, clear_delay_s: float = 2.0) -> None:
        self.limits = limits
        self.active: Dict[str, Alarm] = {}
        # Titreşimi (chattering) önlemek için: bir alarm art arda raise_count
        # ölçümde görülünce açılır, clear_delay_s boyunca görülmezse kapanır.
        self.raise_count = raise_count
        self.clear_delay_s = clear_delay_s
        self._pending: Dict[str, int] = {}
        self._last_seen: Dict[str, float] = {}

    def evaluate(self, s: Optional[Snapshot], comm_lost: bool = False,
                 soh_cells: Optional[List[Optional[float]]] = None):
        """(yeni_alarmlar, kalkan_alarmlar) döndürür."""
        L = self.limits
        found: Dict[str, tuple] = {}

        def add(key: str, level: int, text: str) -> None:
            found[key] = (level, text)

        if comm_lost:
            add("comm", FAULT, f"Haberleşme kesildi (> {L.comm_timeout_s:.1f} s veri yok)")
        if s is not None and not comm_lost:
            for i, v in enumerate(s.cell_v):
                n = i + 1
                if v >= L.cell_ov_fault:
                    add(f"ov_{n}", FAULT, f"Hücre {n} aşırı gerilim: {v:.3f} V ≥ {L.cell_ov_fault:.2f} V")
                elif v >= L.cell_ov_warn:
                    add(f"ov_{n}", WARN, f"Hücre {n} yüksek gerilim: {v:.3f} V")
                if v <= L.cell_uv_fault:
                    add(f"uv_{n}", FAULT, f"Hücre {n} düşük gerilim: {v:.3f} V ≤ {L.cell_uv_fault:.2f} V")
                elif v <= L.cell_uv_warn:
                    add(f"uv_{n}", WARN, f"Hücre {n} düşük gerilim uyarısı: {v:.3f} V")
            if s.cell_v and s.v_delta_mv >= L.imbalance_warn_mv:
                add("imb", WARN, f"Hücre dengesizliği: ΔV = {s.v_delta_mv:.0f} mV")
            for i, t in enumerate(s.temps_c):
                n = i + 1
                if math.isnan(t):
                    continue
                if t >= L.temp_ot_fault:
                    add(f"ot_{n}", FAULT, f"T{n} aşırı sıcaklık: {t:.1f} °C")
                elif t >= L.temp_ot_warn:
                    add(f"ot_{n}", WARN, f"T{n} yüksek sıcaklık: {t:.1f} °C")
                if t <= L.temp_ut_fault:
                    add(f"ut_{n}", FAULT, f"T{n} çok düşük sıcaklık: {t:.1f} °C")
                elif t <= L.temp_ut_warn and s.current_a > 0.05:
                    add(f"ut_{n}", WARN, f"T{n} düşük sıcaklıkta şarj: {t:.1f} °C")
            i_a = s.current_a
            if i_a >= L.charge_oc_fault:
                add("occ", FAULT, f"Şarj aşırı akım: {i_a:.2f} A")
            elif i_a >= L.charge_oc_warn:
                add("occ", WARN, f"Şarj akımı yüksek: {i_a:.2f} A")
            if -i_a >= L.discharge_oc_fault:
                add("ocd", FAULT, f"Deşarj aşırı akım: {-i_a:.2f} A")
            elif -i_a >= L.discharge_oc_warn:
                add("ocd", WARN, f"Deşarj akımı yüksek: {-i_a:.2f} A")
            from .model import STATUS_BITS
            for bit, txt in STATUS_BITS.items():
                if s.status & (1 << bit) and STATUS_LEVELS.get(bit, WARN) > INFO:
                    add(f"st_{bit}", STATUS_LEVELS.get(bit, WARN), f"MCU: {txt}")

        if soh_cells and not comm_lost:
            for i, v in enumerate(soh_cells):
                if v is not None and v < L.soh_warn:
                    add(f"soh_{i + 1}", WARN,
                        f"Hücre {i + 1} SoH %{v:.0f} (ömür sonu sınırı %{L.soh_warn:.0f})")

        now = time.time()
        raised: List[Alarm] = []
        cleared: List[Alarm] = []
        for key, (level, text) in found.items():
            self._last_seen[key] = now
            if key not in self.active:
                cnt = self._pending.get(key, 0) + 1
                self._pending[key] = cnt
                if cnt < self.raise_count and key != "comm":
                    continue
                self._pending.pop(key, None)
                a = Alarm(key, level, text, now)
                self.active[key] = a
                raised.append(a)
            else:
                a = self.active[key]
                if level > a.level:  # uyarıdan arızaya yükseldi
                    raised.append(Alarm(key, level, text, now))
                    a.level = level
                a.text = text
        for key in list(self._pending):
            if key not in found:
                del self._pending[key]
        for key in list(self.active):
            if key in found:
                continue
            # comm alarmı veri gelince hemen kalkar; diğerleri gecikmeli
            delay = 0.0 if key == "comm" or comm_lost else self.clear_delay_s
            if now - self._last_seen.get(key, 0.0) >= delay:
                cleared.append(self.active.pop(key))
        return raised, cleared

    @property
    def worst_level(self) -> int:
        return max((a.level for a in self.active.values()), default=-1)
