"""bq76PL455EVM emülatörü: arayüzün "bq76PL455EVM doğrudan" modunu donanımsız denemek için.

    python tools/bq_emulator.py --tcp 7001
    Arayüzde: Bağlantı = bq76PL455EVM doğrudan, Port = socket://localhost:7001

Gerçek cihazın komut çerçevelerini (bms_ui/bq76pl455.py) çözer, kayıtları tutar,
örnekleme komutuna simüle hücre gerilimleri ve NTC gerilimleriyle yanıt verir.
Yalnızca bu projede kullanılan komutları destekler.
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bms_ui import bq76pl455 as BQ        # noqa: E402
from bms_ui.sim_mcu import SimMcu         # noqa: E402

NTC = (4.97, 10000.0, 10000.0, 3380.0)


# Checksum'a dahil OLMAYAN kayıtlar (durum/arıza/komut); gerisi yapılandırma sayılır
_NOT_CS = {BQ.REG_CMD, BQ.REG_DEV_CNTRL, BQ.REG_STATUS, BQ.REG_FAULT_SUM, BQ.REG_FAULT_UV,
           BQ.REG_FAULT_OV, BQ.REG_FAULT_AUX, BQ.REG_FAULT_2UV, BQ.REG_FAULT_2OV, BQ.REG_FAULT_COM,
           BQ.REG_FAULT_SYS, BQ.REG_FAULT_DEV, BQ.REG_FAULT_GPI, BQ.REG_CSUM, BQ.REG_CSUM_RSLT}


class BqDevice:
    def __init__(self, sim: SimMcu, speed: float = 1.0, faults: bool = False,
                 deaf_frames: int = 0, stuck: bool = False) -> None:
        """Arıza modeli bq76PL455A-Q1 veri sayfasına (SLUSC51C 7.3.12) göre basitleştirilmiştir:
        - kullanılmayan 9-16 kanalları 0 V okur; NCHAN'dan büyük kanalların karşılaştırıcısı kapalı
        - karşılaştırıcı UV (FAULT_2UV): latched modda FAULT_SUM yazmasıyla temizlenir;
          unlatched modda yazma etkisiz, birden fazla bit set iken birbirini tutar (takılır)
        - FAULT_SYS her zaman kilitli, SYS_RESET açılışta set
        - USER_CKSUM_ERR: CSUM != CSUM_RSLT iken set (MASK_DEV yalnız yenisini engeller)
        - DEV_CNTRL SOFT_RESET: açılış durumuna döner
        faults: açılışta EEPROM checksum'ı uyuşmuyor (gerçek EVM'de görülen CHIP).
        stuck: önceki oturumda eski (0x19) başlatmayla takılı kalmış cihaz.
        deaf_frames: ilk N çerçeveyi yok say (uyanması geciken cihaz)."""
        self.sim = sim
        self.faults = faults
        self.deaf_frames = deaf_frames
        self.sim.auto_balance = False
        self.speed = speed
        self._cells = list(self.sim.step(0.01).cell_v)
        self.buf = bytearray()
        self._last = time.monotonic()
        self.crc_errors = 0
        self.resets = 0
        self._power_up()
        if stuck:
            self.regs[BQ.REG_DEVCONFIG] = 0x19
            self.regs[BQ.REG_NCHAN] = 8
            self.regs[BQ.REG_FAULT_2UV] = 0xFF00
            self._tick()

    def _power_up(self) -> None:
        self.regs = {BQ.REG_ADDR: 0, BQ.REG_NCHAN: 16, BQ.REG_CHANNELS: 0, BQ.REG_CBENBL: 0,
                     BQ.REG_DEVCONFIG: 0x10, BQ.REG_COMP_UV: 0x00, BQ.REG_COMP_OV: 0xFE,
                     BQ.REG_MASK_DEV: 0, BQ.REG_STATUS: 0x81, BQ.REG_FAULT_SYS: 0x80,
                     BQ.REG_FAULT_2UV: 0, BQ.REG_FAULT_DEV: 0, BQ.REG_FAULT_SUM: 0}
        self.regs[BQ.REG_CSUM] = self._csum_rslt() ^ (1 if self.faults else 0)
        self.sim.manual_mask = 0
        self._tick()

    def _csum_rslt(self) -> int:
        items = sorted((k, v) for k, v in self.regs.items() if k not in _NOT_CS)
        return BQ.crc16_ibm(repr(items).encode()) * 0x10001 & 0xFFFFFFFF

    def _cell_voltages(self):
        return [self._cells[i] if i < len(self._cells) else 0.0 for i in range(16)]

    def _tick(self) -> None:
        r = self.regs
        dc = r[BQ.REG_DEVCONFIG]
        unlatched = bool(dc & 0x01)
        comp_cfg = (dc >> 2) & 0x3
        nchan = r[BQ.REG_NCHAN] or 1
        thr = BQ.comp_uv_volts(r[BQ.REG_COMP_UV])
        cond = 0
        if comp_cfg == 0:
            cond = sum(1 << i for i, v in enumerate(self._cell_voltages()) if i < nchan and v < thr)
        uv = r[BQ.REG_FAULT_2UV] | cond
        if unlatched and cond == 0 and bin(uv).count("1") <= 1 and not (r[BQ.REG_FAULT_SYS] & 0x0F):
            uv = 0
        r[BQ.REG_FAULT_2UV] = uv
        rslt = self._csum_rslt()
        r[BQ.REG_CSUM_RSLT] = rslt
        dev = r[BQ.REG_FAULT_DEV]
        if r[BQ.REG_CSUM] == rslt:
            dev &= ~0x8000
        elif not r[BQ.REG_MASK_DEV] & 0x8000:
            dev |= 0x8000
        r[BQ.REG_FAULT_DEV] = dev
        r[BQ.REG_FAULT_SUM] = ((0x0800 if uv else 0) | (0x0100 if r[BQ.REG_FAULT_SYS] else 0)
                               | (0x0080 if dev else 0))

    def feed(self, data: bytes) -> bytes:
        """Gelen baytları işle, gönderilecek yanıtları döndür."""
        self.buf += data
        out = bytearray()
        while self.buf:
            hdr = self.buf[0]
            if not hdr & 0x80:
                del self.buf[0]
                continue
            req = hdr & 0x70
            n = hdr & 0x07
            n = 8 if n == 7 else n
            alen = 0 if req in (BQ.ALL_R, BQ.ALL_NR) else 1
            rlen = 2 if hdr & 0x08 else 1
            total = 1 + alen + rlen + n + 2
            if len(self.buf) < total:
                break
            fr = bytes(self.buf[:total])
            del self.buf[:total]
            c = BQ.crc16_ibm(fr[:-2])
            if fr[-2:] != bytes([c & 0xFF, c >> 8]):
                self.crc_errors += 1
                continue
            if self.deaf_frames > 0:
                self.deaf_frames -= 1
                continue
            reg = int.from_bytes(fr[1 + alen: 1 + alen + rlen], "big")
            payload = fr[1 + alen + rlen: -2]
            out += self._handle(req, reg, payload)
        return bytes(out)

    def _resp(self, data: bytes) -> bytes:
        body = bytes([len(data) - 1]) + data
        c = BQ.crc16_ibm(body)
        return body + bytes([c & 0xFF, c >> 8])

    def _handle(self, req: int, reg: int, payload: bytes) -> bytes:
        with_resp = req in (BQ.SGL_R, BQ.GRP_R, BQ.ALL_R)
        if reg == BQ.REG_CMD and with_resp:
            out = self._resp(self._sample())
            self._tick()
            return out
        if with_resp:   # kayıt okuma: payload[0] = bayt sayısı - 1
            nb = payload[0] + 1
            return self._resp(int(self.regs.get(reg, 0)).to_bytes(nb, "big"))
        val = int.from_bytes(payload, "big") if payload else 0
        r = self.regs
        latched = not r[BQ.REG_DEVCONFIG] & 0x01
        if reg == BQ.REG_DEV_CNTRL and val & BQ.DEV_CNTRL_SOFT_RESET:
            self.resets += 1
            self._power_up()
            return b""
        if reg == BQ.REG_FAULT_SUM:      # 1 yazılan türlerin tüm ayrıntı bitleri sıfırlanır
            if val & 0x0800 and latched:
                r[BQ.REG_FAULT_2UV] = 0
            if val & 0x0100:
                r[BQ.REG_FAULT_SYS] = 0
            if val & 0x0080:
                r[BQ.REG_FAULT_DEV] &= 0x8000     # checksum hatası yazmayla silinmez
        elif reg == BQ.REG_FAULT_2UV:
            if latched:
                r[reg] &= ~val
        elif reg == BQ.REG_FAULT_SYS:
            r[reg] &= ~val
        elif reg == BQ.REG_FAULT_DEV:
            r[reg] &= ~(val & 0x7FFF)
        elif reg == BQ.REG_STATUS:
            r[reg] &= ~(val & 0x38)
        elif reg == BQ.REG_DEV_CNTRL:
            pass
        else:
            r[reg] = val
        if reg == BQ.REG_CBENBL:
            self.sim.manual_mask = val
        self._tick()
        return b""

    def _sample(self) -> bytes:
        now = time.monotonic()
        dt = min(5.0, now - self._last)
        self._last = now
        s = self.sim.step(max(0.01, dt) * self.speed)
        self._cells = list(s.cell_v)
        ch = self.regs.get(BQ.REG_CHANNELS, 0)
        cells_mask = (ch >> 16) & 0xFFFF
        aux_mask = (ch >> 8) & 0xFF
        vals = []
        for i in range(15, -1, -1):
            if cells_mask & (1 << i):
                v = s.cell_v[i] if i < len(s.cell_v) else 0.0
                vals.append(v)
        for i in range(7, -1, -1):
            if aux_mask & (1 << i):
                t = s.temps_c[i] if i < len(s.temps_c) else 25.0
                vals.append(0.0 if t != t else BQ.ntc_voltage(t, *NTC))
        return b"".join(int(round(max(0.0, min(5.0, v)) / 5.0 * 65535)).to_bytes(2, "big") for v in vals)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tcp", type=int, default=7001)
    ap.add_argument("--profile", default="pulse")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--ariza", action="store_true", help="açılışta kullanıcı checksum'ı uyuşmasın (CHIP)")
    ap.add_argument("--takili", action="store_true",
                    help="eski 0x19 başlatmasıyla CMPUV'de takılı kalmış cihazı taklit et")
    ap.add_argument("--uykulu", type=int, default=0, help="ilk N çerçeveyi yanıtlama")
    a = ap.parse_args()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", a.tcp))
    srv.listen(1)
    while True:
        print(f"bq76PL455 emülatörü: socket://localhost:{a.tcp}")
        conn, _ = srv.accept()
        sim = SimMcu()
        sim.set_profile(a.profile)
        dev = BqDevice(sim, a.speed, faults=a.ariza, deaf_frames=a.uykulu, stuck=a.takili)
        print("bağlandı")
        with conn:
            while True:
                try:
                    d = conn.recv(4096)
                except OSError:
                    break
                if not d:
                    break
                r = dev.feed(d)
                if r:
                    conn.sendall(r)
        print("bağlantı kapandı")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
