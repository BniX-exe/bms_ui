"""PC tarafında basit SoC tahmini (MCU SoC göndermiyorsa kullanılır).

Yöntem: Coulomb sayımı + OCV düzeltmesi.
 - İlk ölçümde (veya akım uzun süre ~0 ise) ortalama hücre geriliminden
   OCV tablosu ile başlangıç SoC'u bulunur.
 - Sonra akım zamana göre entegre edilir: dSoC = I*dt / (3600*C) * 100
 - Başlangıçta V - I*R0 ile yük altındaki gerilim düşümü kabaca düzeltilir.
 - Akım |I| < rest_current_a olarak rest_time_s boyunca kalırsa SoC
   yavaşça OCV değerine çekilir (sürüklenmeyi azaltır).
Bu bir başlangıç modelidir; araştırma raporundaki EKF gibi yöntemler için
temel/karşılaştırma görevi görür.
"""
from __future__ import annotations

from typing import Optional

from .config import ocv_to_soc
from .model import Snapshot


class SocEstimator:
    def __init__(self, capacity_ah: float, chemistry: str,
                 rest_current_a: float = 0.05, rest_time_s: float = 60.0,
                 r0_ohm: float = 0.0) -> None:
        self.r0_ohm = r0_ohm
        self.capacity_ah = capacity_ah
        self.chemistry = chemistry
        self.rest_current_a = rest_current_a
        self.rest_time_s = rest_time_s
        self.soc: Optional[float] = None
        self.ah_counter = 0.0          # toplam net Ah (+ şarj)
        self.ah_charged = 0.0
        self.ah_discharged = 0.0
        self._last_ms: Optional[int] = None
        self._rest_s = 0.0

    def reset(self) -> None:
        self.soc = None
        self._last_ms = None
        self._rest_s = 0.0

    def update(self, s: Snapshot) -> float:
        avg_v = sum(s.cell_v) / max(1, len(s.cell_v))
        avg_v -= s.current_a * self.r0_ohm   # yük altındaki IR düşümünü düzelt
        ocv_soc = ocv_to_soc(avg_v, self.chemistry)
        if self.soc is None or self._last_ms is None:
            self.soc = ocv_soc
            self._last_ms = s.mcu_time_ms
            return self.soc
        dt = (s.mcu_time_ms - self._last_ms) / 1000.0
        self._last_ms = s.mcu_time_ms
        if dt <= 0 or dt > 30:   # MCU reset veya uzun kopukluk: OCV'ye dön
            self.soc = ocv_soc
            return self.soc
        dah = s.current_a * dt / 3600.0
        self.ah_counter += dah
        if dah > 0:
            self.ah_charged += dah
        else:
            self.ah_discharged -= dah
        self.soc += dah / self.capacity_ah * 100.0
        if abs(s.current_a) < self.rest_current_a:
            self._rest_s += dt
            if self._rest_s > self.rest_time_s:
                self.soc += (ocv_soc - self.soc) * min(1.0, dt / 30.0)
        else:
            self._rest_s = 0.0
        self.soc = max(0.0, min(100.0, self.soc))
        return self.soc
