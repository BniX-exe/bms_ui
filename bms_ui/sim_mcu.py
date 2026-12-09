"""Donanım olmadan test için TMS570 + bq76PL455 + akım kartı benzetimi.

Basit eşdeğer devre modeli (her hücre için):
    V = OCV(SoC) + I*R0 + V_rc,     dV_rc/dt = (I*R1 - V_rc) / tau
I > 0 şarj, I < 0 deşarj. Sıcaklık: I²R ısınma + ortama soğuma.
MCU davranışı da benzetilir: dengeleme komutları, otomatik dengeleme,
düşük/yüksek gerilimde FET açma, arıza bitleri.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import List

from .config import soc_to_ocv
from .model import Snapshot
from . import protocol as P

PROFILES = {
    "rest": "Bekleme (akım yok)",
    "discharge": "Sabit deşarj (1C)",
    "charge": "CC-CV şarj (0.5C)",
    "pulse": "Darbeli yük (sürüş benzeri)",
    "cycle": "Şarj/deşarj döngüsü (döngü cihazı gibi)",
}


@dataclass
class SimCell:
    capacity_ah: float
    soc: float
    r0: float = 0.030
    r1: float = 0.015
    tau: float = 30.0
    v_rc: float = 0.0
    leak_a: float = 0.0     # iç sızıntı (arıza enjeksiyonu)


@dataclass
class SimFaults:
    overheat_cell: int = 0          # 0 = yok, n = n. hücrenin sensörü ısınır
    sensor_open: int = 0            # 0 = yok, n = Tn açık devre
    comm_dropout: bool = False      # MCU veri göndermiyor
    leaky_cell: int = 0             # 0 = yok, n = n. hücrede iç sızıntı
    adc_error: bool = False         # akım ADC hatası


class SimMcu:
    def __init__(self, n_cells: int = 8, n_temps: int = 4, capacity_ah: float = 2.5,
                 chemistry: str = "NMC", v_max: float = 4.20, v_min: float = 3.00,
                 seed: int = 1, aged_cell: int = 4) -> None:
        self.rng = random.Random(seed)
        self.chemistry = chemistry
        self.capacity_ah = capacity_ah
        self.v_max, self.v_min = v_max, v_min
        self.cells: List[SimCell] = []
        for i in range(n_cells):
            c = SimCell(capacity_ah=capacity_ah * self.rng.uniform(0.96, 1.03),
                        soc=55.0 + self.rng.uniform(-1.5, 1.5),
                        r0=0.030 * self.rng.uniform(0.9, 1.15))
            self.cells.append(c)
        if n_cells >= 3:
            self.cells[2].soc += 5.0   # dengesiz bir hücre: dengelemeyi göstermek için
        if n_cells >= 4 and aged_cell:
            # yaşlanmış hücre: SoH özelliğini göstermek için
            c = self.cells[aged_cell - 1]
            c.capacity_ah = capacity_ah * 0.85
            c.r0 *= 1.6
        self.n_temps = n_temps
        self.temps = [25.0 + self.rng.uniform(-0.3, 0.3) for _ in range(n_temps)]
        self.ambient = 25.0
        self.time_ms = 0
        self.seq = 0
        self.profile = "pulse"
        self._profile_t = 0.0
        self._cycle_phase = "discharge"
        self._last_phase = "discharge"
        self._cv_current = 0.0
        self.current = 0.0
        self.manual_mask = 0
        self.auto_balance = True
        self.balance_thr_mv = 10
        self.balance_current_a = 0.10   # pasif dengeleme direnci akımı (varsayım)
        self.balance_mask = 0
        self.chg_fet_open = False
        self.dsg_fet_open = False
        self.latched_status = 0
        self.faults = SimFaults()
        self.ot_cutoff_c = 60.0
        self.ot_tripped = False
        self.period_ms = 200
        self.text_queue: List[str] = []

    # ------------------------------------------------------------------
    def set_profile(self, name: str) -> None:
        self.profile = name
        self._profile_t = 0.0
        self._cycle_phase = "discharge"
        if name == "cycle":
            # döngü dinlenmeyle başlar: SoH için başlangıç OCV noktası
            self._cycle_phase = "rest_cycle"
            self._last_phase = "charge"
        self._cv_current = 0.5 * self.capacity_ah
        self.chg_fet_open = self.dsg_fet_open = False
        self.text_queue.append(f"Profil: {PROFILES.get(name, name)}")

    def cell_voltages(self) -> List[float]:
        return [soc_to_ocv(c.soc, self.chemistry) + self.current * c.r0 + c.v_rc
                for c in self.cells]

    def _target_current(self, dt: float) -> float:
        C = self.capacity_ah
        vs = self.cell_voltages()
        vmax, vmin = max(vs), min(vs)
        prof = self.profile
        if prof == "cycle":
            prof = self._cycle_phase
        if prof == "rest_cycle":
            if self._profile_t > 600:  # 10 dk dinlenme
                self._cycle_phase = "charge" if self._last_phase == "discharge" else "discharge"
                self._profile_t = 0.0
                self._cv_current = 0.5 * C
            return 0.0
        if prof == "rest":
            return 0.0
        if prof == "discharge":
            if vmin <= self.v_min:
                self.dsg_fet_open = True
                self.text_queue.append("Deşarj kesildi: en düşük hücre alt limitte")
                return self._end_phase("discharge")
            return 0.0 if self.dsg_fet_open else -1.0 * C
        if prof == "charge":
            if self.chg_fet_open:
                return 0.0
            # CC fazı, sonra CV: en yüksek hücre v_max'ı geçmeyecek şekilde akımı azalt
            if vmax >= self.v_max:
                self._cv_current = max(0.0, self._cv_current - 0.02 * C * dt)
            else:
                self._cv_current = min(0.5 * C, self._cv_current + 0.01 * C * dt)
            if self._cv_current < C / 20 and vmax >= self.v_max - 0.01:
                self.chg_fet_open = True
                self.text_queue.append("Şarj tamamlandı (C/20 kesme)")
                return self._end_phase("charge")
            return self._cv_current
        if prof == "pulse":
            t = self._profile_t
            base = -0.6 * C - 0.4 * C * math.sin(t / 45.0) - 0.6 * C * max(0.0, math.sin(t / 17.0)) ** 6
            base -= 0.3 * C if (t % 20) < 10 else 0.0   # basamaklar (iç direnç ölçümü için)
            if (t % 240) > 205:
                base = 0.4 * C  # rejeneratif fren
            if vmin <= self.v_min + 0.05:
                self.set_profile("charge")
            return base
        return 0.0

    def _end_phase(self, phase: str) -> float:
        if self.profile == "cycle":
            self._last_phase = phase
            self._cycle_phase = "rest_cycle"
            self._profile_t = 0.0
            self.chg_fet_open = self.dsg_fet_open = False
        return 0.0

    # ------------------------------------------------------------------
    def step(self, dt: float) -> Snapshot:
        """dt saniye ilerlet ve bir ölçüm döndür."""
        self._profile_t += dt
        self.time_ms += int(dt * 1000)
        target = self._target_current(dt)
        # MCU koruması: aşırı sıcaklıkta FET'leri aç (arızalar temizlenene kadar kilitli)
        if max(self.temps, default=0.0) >= self.ot_cutoff_c and not self.ot_tripped:
            self.ot_tripped = True
            self.chg_fet_open = self.dsg_fet_open = True
            self.text_queue.append(f"Aşırı sıcaklık koruması: akım kesildi (≥ {self.ot_cutoff_c:.0f} °C)")
        if self.ot_tripped:
            self.chg_fet_open = self.dsg_fet_open = True
        if (target > 0 and self.chg_fet_open) or (target < 0 and self.dsg_fet_open):
            target = 0.0
        # Akım kaynağının sonlu yükselme hızı
        self.current += (target - self.current) * min(1.0, dt / 0.5)

        vs = self.cell_voltages()
        vmin = min(vs)
        # Dengeleme kararı (MCU benzeri)
        if self.auto_balance:
            mask = 0
            if self.current >= -0.05:  # şarjda veya beklemede dengele
                for i, v in enumerate(vs):
                    if (v - vmin) * 1000 > self.balance_thr_mv:
                        mask |= 1 << i
            self.balance_mask = mask
        else:
            self.balance_mask = self.manual_mask

        for i, c in enumerate(self.cells):
            i_cell = self.current
            if self.balance_mask & (1 << i):
                i_cell -= self.balance_current_a
            if self.faults.leaky_cell == i + 1:
                i_cell -= 0.25
            c.soc += i_cell * dt / 3600.0 / c.capacity_ah * 100.0
            c.soc = max(-2.0, min(102.0, c.soc))
            c.v_rc += (self.current * c.r1 - c.v_rc) * min(1.0, dt / c.tau)

        # Termal model: her sensör ardışık hücre grubunu görür
        per = max(1, math.ceil(len(self.cells) / max(1, self.n_temps)))
        for k in range(self.n_temps):
            group = self.cells[k * per:(k + 1) * per]
            p = sum(self.current ** 2 * c.r0 for c in group)
            p += sum(0.4 for j in range(k * per, (k + 1) * per) if self.balance_mask & (1 << j))
            if self.faults.overheat_cell and (self.faults.overheat_cell - 1) // per == k:
                p += 6.0
            dT = (p * 8.0 - (self.temps[k] - self.ambient) / 1.0) * dt / 200.0
            self.temps[k] += dT

        self.seq = (self.seq + 1) & 0xFF
        status = self.latched_status
        temps = [t + self.rng.gauss(0, 0.05) for t in self.temps]
        if self.faults.sensor_open:
            idx = self.faults.sensor_open - 1
            if 0 <= idx < len(temps):
                temps[idx] = float("nan")
                status |= 1 << 4
        if self.faults.adc_error:
            status |= 1 << 5
        if self.chg_fet_open:
            status |= 1 << 6
        if self.dsg_fet_open:
            status |= 1 << 7
        if self.auto_balance:
            status |= 1 << 8
        vs = [v + self.rng.gauss(0, 0.0008) for v in self.cell_voltages()]
        for v in vs:
            if v > self.v_max + 0.05:
                self.latched_status |= 1 << 2
            if v < self.v_min - 0.2:
                self.latched_status |= 1 << 3
        cur = 0.0 if self.faults.adc_error else self.current + self.rng.gauss(0, 0.004)
        return Snapshot(mcu_time_ms=self.time_ms, cell_v=vs, temps_c=temps,
                        pack_v=sum(vs), current_a=cur, balance_mask=self.balance_mask,
                        status=status, mcu_soc=None, seq=self.seq)

    # ------------------------------------------------------------------
    def handle_command(self, cmd: int, args: tuple) -> int:
        """Komutu uygula. 0 = başarılı, 1 = hata."""
        if cmd == P.CMD_PING:
            return 0
        if cmd == P.CMD_SET_BALANCE_MASK:
            self.auto_balance = False
            self.manual_mask = args[0] & ((1 << len(self.cells)) - 1)
            return 0
        if cmd == P.CMD_SET_AUTO_BALANCE:
            self.auto_balance = bool(args[0])
            self.balance_thr_mv = int(args[1])
            if not self.auto_balance:
                self.manual_mask = 0
            return 0
        if cmd == P.CMD_SET_PERIOD:
            if 50 <= args[0] <= 5000:
                self.period_ms = int(args[0])
                return 0
            return 1
        if cmd == P.CMD_CLEAR_FAULTS:
            self.latched_status = 0
            self.ot_tripped = False
            self.chg_fet_open = self.dsg_fet_open = False
            return 0
        return 1
