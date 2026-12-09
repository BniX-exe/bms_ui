"""Veri modeli: MCU'dan gelen bir ölçüm anı (snapshot)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

# MCU'nun status (durum) kelimesindeki bitler. Firmware tarafında
# firmware/bms_frame.h içindeki BMS_STATUS_* ile birebir aynı olmalı.
STATUS_BITS = {
    0: "bq76PL455 haberleşme hatası",
    1: "bq76PL455 donanım arıza (nFAULT)",
    2: "Donanım aşırı gerilim (OV)",
    3: "Donanım düşük gerilim (UV)",
    4: "Sıcaklık sensörü açık devre",
    5: "Akım ADC (LTC2484) hatası",
    6: "Şarj kontaktörü/FET açık",
    7: "Deşarj kontaktörü/FET açık",
    8: "MCU dengelemeyi otomatik yönetiyor",
    9: "Akım ölçülmüyor (bq doğrudan mod)",
    15: "MCU watchdog reset sonrası",
}

SOC_NOT_AVAILABLE = 0xFFFF


@dataclass
class Snapshot:
    """Tek bir ölçüm anı. Birimler SI'ye çevrilmiş haldedir."""

    mcu_time_ms: int                 # MCU'nun açılıştan beri geçen süresi
    cell_v: List[float]              # Hücre gerilimleri [V]
    temps_c: List[float]             # Sıcaklıklar [°C] (NaN = sensör yok)
    pack_v: float                    # Paket gerilimi [V]
    current_a: float                 # Akım [A]  (+ şarj, - deşarj)
    balance_mask: int = 0            # bit i = hücre i+1 dengeleniyor
    status: int = 0                  # STATUS_BITS
    mcu_soc: Optional[float] = None  # MCU SoC hesaplıyorsa [%], yoksa None
    seq: int = 0                     # Çerçeve sıra numarası (kayıp tespiti)
    host_time: float = field(default=0.0)  # PC'de alındığı an (time.time())

    @property
    def n_cells(self) -> int:
        return len(self.cell_v)

    @property
    def v_max(self) -> float:
        return max(self.cell_v) if self.cell_v else 0.0

    @property
    def v_min(self) -> float:
        return min(self.cell_v) if self.cell_v else 0.0

    @property
    def v_delta_mv(self) -> float:
        return (self.v_max - self.v_min) * 1000.0

    def is_balancing(self, cell_index: int) -> bool:
        return bool(self.balance_mask & (1 << cell_index))

    def status_texts(self) -> List[str]:
        return [txt for bit, txt in STATUS_BITS.items() if self.status & (1 << bit)]
