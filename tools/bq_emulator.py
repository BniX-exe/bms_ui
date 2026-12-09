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

NTC = (5.0, 10000.0, 10000.0, 3435.0)


class BqDevice:
    def __init__(self, sim: SimMcu, speed: float = 1.0, faults: bool = False,
                 deaf_frames: int = 0) -> None:
        """faults: gerçek EVM'de görülen 0x0980 durumunu taklit et (CMPUV kalıcı,
        SYS ve CHIP temizlenebilir). deaf_frames: ilk N çerçeveyi yok say
        (uyanması geciken cihaz)."""
        self.sim = sim
        self.faults = faults
        self.deaf_frames = deaf_frames
        self.sim.auto_balance = False
        self.speed = speed
        self.regs = {BQ.REG_ADDR: 0, BQ.REG_NCHAN: 16, BQ.REG_CHANNELS: 0, BQ.REG_CBENBL: 0,
                     BQ.REG_FAULT_SUM: 0, BQ.REG_STATUS: 0}
        if faults:
            self.regs.update({BQ.REG_FAULT_SUM: 0x0980, BQ.REG_FAULT_2UV: 0xFF00,
                              BQ.REG_FAULT_SYS: 0x80, BQ.REG_FAULT_DEV: 0x8000})
        self.buf = bytearray()
        self._last = time.monotonic()
        self.crc_errors = 0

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
            return self._resp(self._sample())
        if with_resp:   # kayıt okuma: payload[0] = bayt sayısı - 1
            nb = payload[0] + 1
            return self._resp(int(self.regs.get(reg, 0)).to_bytes(nb, "big"))
        val = int.from_bytes(payload, "big") if payload else 0
        if reg == BQ.REG_FAULT_SUM:      # 1 yazılan bitler temizlenir
            self.regs[reg] = self.regs.get(reg, 0) & ~val
            if self.faults:              # karşılaştırıcı UV durumu sürüyor -> tekrar set
                self.regs[reg] |= 0x0800
                if (self.regs.get(BQ.REG_MASK_DEV, 0) & 0x8000) == 0:
                    self.regs[reg] |= 0x0080
        else:
            self.regs[reg] = val
        if reg == BQ.REG_CBENBL:
            self.sim.manual_mask = val
        return b""

    def _sample(self) -> bytes:
        now = time.monotonic()
        dt = min(5.0, now - self._last)
        self._last = now
        s = self.sim.step(max(0.01, dt) * self.speed)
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
    ap.add_argument("--ariza", action="store_true", help="EVM'de görülen FAULT_SUM 0x0980 durumunu taklit et")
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
        dev = BqDevice(sim, a.speed, faults=a.ariza, deaf_frames=a.uykulu)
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
