"""TMS570 <-> PC haberleşme protokolü (sürüm 1).

Ayrıntılı açıklama: docs/PROTOKOL.md
Tüm çok baytlı alanlar KÜÇÜK-UÇLU (little-endian) gönderilir.
Not: TMS570 big-endian bir işlemcidir; firmware alanları bayt bayt
kaydırarak yazmalıdır (firmware/bms_frame.c bunu yapar).

--- UART/USB-seri çerçevesi ---
  0xAA 0x55 | VER | TYPE | SEQ | LEN | PAYLOAD (LEN bayt) | CRC16 (LE)
  CRC16-CCITT-FALSE (poly 0x1021, init 0xFFFF), VER..PAYLOAD üzerinden.

--- CAN eşlemesi (klasik CAN, 11-bit ID, 8 bayt) ---
  BASE+0..3 : hücre gerilimleri, her mesajda 4 hücre (uint16 mV)  -> 16 hücreye kadar
  BASE+4..7 : sıcaklıklar, her mesajda 4 kanal (int16, 0.1 °C)    -> 16 kanala kadar
  BASE+8    : paket gerilimi uint32 mV | akım int32 mA
  BASE+9    : balance_mask u16 | status u16 | soc u16 (0.01 %) | n_cells u8 | n_temps u8
              (BASE+9 en son gönderilir; alıcı ölçüm anını bu mesajla tamamlar)
  BASE+10   : mcu_time_ms u32 | seq u8 | rezerv
  BASE+0x10 : PC -> MCU komut  (bayt0 = komut kodu, kalanı parametre)
  BASE+0x11 : MCU -> PC ACK    (bayt0 = komut kodu, bayt1 = sonuç)
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .model import SOC_NOT_AVAILABLE, Snapshot

PROTOCOL_VERSION = 1
SOF = b"\xAA\x55"
MAX_PAYLOAD = 255

# Çerçeve tipleri
TYPE_MEASUREMENT = 0x01
TYPE_TEXT = 0x02          # MCU'dan serbest metin/log (UTF-8)
TYPE_CMD = 0x10           # PC -> MCU
TYPE_ACK = 0x7F           # MCU -> PC

# Komut kodları (TYPE_CMD payload[0])
CMD_PING = 0x01
CMD_SET_BALANCE_MASK = 0x02   # param: uint16 mask (manuel dengeleme)
CMD_SET_AUTO_BALANCE = 0x03   # param: uint8 0/1, uint16 eşik mV
CMD_SET_PERIOD = 0x04         # param: uint16 ölçüm periyodu ms
CMD_CLEAR_FAULTS = 0x05

CMD_NAMES = {
    CMD_PING: "PING",
    CMD_SET_BALANCE_MASK: "Manuel dengeleme",
    CMD_SET_AUTO_BALANCE: "Otomatik dengeleme",
    CMD_SET_PERIOD: "Ölçüm periyodu",
    CMD_CLEAR_FAULTS: "Arızaları temizle",
}

TEMP_NOT_PRESENT = -32768  # int16 değeri: sensör yok / açık devre


def crc16_ccitt(data: bytes, crc: int = 0xFFFF) -> int:
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


# --------------------------------------------------------------------------
# Payload kodlama / çözme
# --------------------------------------------------------------------------

def _temp_to_raw(t: float) -> int:
    if t is None or math.isnan(t):
        return TEMP_NOT_PRESENT
    return max(-32767, min(32767, int(round(t * 10))))


def _raw_to_temp(r: int) -> float:
    return float("nan") if r == TEMP_NOT_PRESENT else r / 10.0


def encode_measurement_payload(s: Snapshot) -> bytes:
    """Ölçüm payload'ı:
    u32 mcu_time_ms | u8 n_cells | u16 cell_mV[n] | u8 n_temps | i16 temp_0.1C[m]
    | u32 pack_mV | i32 current_mA | u16 balance_mask | u16 status | u16 soc_0.01%
    """
    out = bytearray()
    out += struct.pack("<IB", s.mcu_time_ms & 0xFFFFFFFF, len(s.cell_v))
    out += struct.pack("<%dH" % len(s.cell_v),
                       *[max(0, min(65535, int(round(v * 1000)))) for v in s.cell_v])
    out += struct.pack("<B", len(s.temps_c))
    out += struct.pack("<%dh" % len(s.temps_c), *[_temp_to_raw(t) for t in s.temps_c])
    soc_raw = SOC_NOT_AVAILABLE if s.mcu_soc is None else int(round(s.mcu_soc * 100))
    out += struct.pack("<IiHHH",
                       max(0, int(round(s.pack_v * 1000))),
                       int(round(s.current_a * 1000)),
                       s.balance_mask & 0xFFFF, s.status & 0xFFFF, soc_raw & 0xFFFF)
    return bytes(out)


def decode_measurement_payload(p: bytes, seq: int = 0) -> Snapshot:
    try:
        t_ms, n = struct.unpack_from("<IB", p, 0)
        off = 5
        cells = struct.unpack_from("<%dH" % n, p, off)
        off += 2 * n
        (m,) = struct.unpack_from("<B", p, off)
        off += 1
        temps = struct.unpack_from("<%dh" % m, p, off)
        off += 2 * m
        pack_mv, cur_ma, bal, status, soc = struct.unpack_from("<IiHHH", p, off)
    except struct.error as e:
        raise ValueError(f"Ölçüm payload'ı kısa/bozuk: {e}") from e
    return Snapshot(
        mcu_time_ms=t_ms,
        cell_v=[c / 1000.0 for c in cells],
        temps_c=[_raw_to_temp(t) for t in temps],
        pack_v=pack_mv / 1000.0,
        current_a=cur_ma / 1000.0,
        balance_mask=bal,
        status=status,
        mcu_soc=None if soc == SOC_NOT_AVAILABLE else soc / 100.0,
        seq=seq,
    )


def encode_command_payload(cmd: int, *args) -> bytes:
    if cmd == CMD_PING or cmd == CMD_CLEAR_FAULTS:
        return bytes([cmd])
    if cmd == CMD_SET_BALANCE_MASK:
        return struct.pack("<BH", cmd, args[0] & 0xFFFF)
    if cmd == CMD_SET_AUTO_BALANCE:
        return struct.pack("<BBH", cmd, 1 if args[0] else 0, int(args[1]) & 0xFFFF)
    if cmd == CMD_SET_PERIOD:
        return struct.pack("<BH", cmd, int(args[0]) & 0xFFFF)
    raise ValueError(f"Bilinmeyen komut: {cmd}")


def decode_command_payload(p: bytes) -> Tuple[int, tuple]:
    cmd = p[0]
    if cmd in (CMD_PING, CMD_CLEAR_FAULTS):
        return cmd, ()
    if cmd == CMD_SET_BALANCE_MASK:
        return cmd, struct.unpack_from("<H", p, 1)
    if cmd == CMD_SET_AUTO_BALANCE:
        en, thr = struct.unpack_from("<BH", p, 1)
        return cmd, (bool(en), thr)
    if cmd == CMD_SET_PERIOD:
        return cmd, struct.unpack_from("<H", p, 1)
    raise ValueError(f"Bilinmeyen komut: {cmd}")


# --------------------------------------------------------------------------
# UART çerçeveleme
# --------------------------------------------------------------------------

def build_frame(ftype: int, payload: bytes, seq: int = 0) -> bytes:
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("payload 255 bayttan uzun")
    body = bytes([PROTOCOL_VERSION, ftype, seq & 0xFF, len(payload)]) + payload
    return SOF + body + struct.pack("<H", crc16_ccitt(body))


@dataclass
class Frame:
    ftype: int
    seq: int
    payload: bytes


class FrameParser:
    """Bayt akışından çerçeve çıkaran durum makinesi.

    Gürültüye/yarım çerçeveye dayanıklıdır: CRC hatasında 1 bayt kaydırıp
    yeniden SOF arar. İstatistikler UI'da gösterilir.
    """

    def __init__(self) -> None:
        self.buf = bytearray()
        self.frames_ok = 0
        self.crc_errors = 0
        self.bytes_dropped = 0

    def feed(self, data: bytes) -> List[Frame]:
        self.buf += data
        frames: List[Frame] = []
        while True:
            idx = self.buf.find(SOF)
            if idx < 0:
                # Son bayt 0xAA olabilir, onu sakla
                keep = 1 if self.buf.endswith(SOF[:1]) else 0
                self.bytes_dropped += len(self.buf) - keep
                del self.buf[: len(self.buf) - keep]
                break
            if idx > 0:
                self.bytes_dropped += idx
                del self.buf[:idx]
            if len(self.buf) < 6:
                break
            ver, ftype, seq, ln = self.buf[2], self.buf[3], self.buf[4], self.buf[5]
            total = 2 + 4 + ln + 2
            if len(self.buf) < total:
                break
            body = bytes(self.buf[2: 6 + ln])
            (crc_rx,) = struct.unpack_from("<H", self.buf, 6 + ln)
            if ver != PROTOCOL_VERSION or crc16_ccitt(body) != crc_rx:
                self.crc_errors += 1
                del self.buf[:1]
                continue
            frames.append(Frame(ftype, seq, bytes(self.buf[6: 6 + ln])))
            self.frames_ok += 1
            del self.buf[:total]
        return frames


# --------------------------------------------------------------------------
# CAN eşlemesi
# --------------------------------------------------------------------------

DEFAULT_CAN_BASE_ID = 0x100
CAN_CMD_OFFSET = 0x10
CAN_ACK_OFFSET = 0x11


def snapshot_to_can(s: Snapshot, base: int = DEFAULT_CAN_BASE_ID) -> List[Tuple[int, bytes]]:
    """Bir ölçüm anını (id, data) CAN mesaj listesine çevirir."""
    msgs: List[Tuple[int, bytes]] = []
    cells = [max(0, min(65535, int(round(v * 1000)))) for v in s.cell_v]
    for i in range(0, len(cells), 4):
        chunk = cells[i: i + 4] + [0] * (4 - len(cells[i: i + 4]))
        msgs.append((base + i // 4, struct.pack("<4H", *chunk)))
    temps = [_temp_to_raw(t) for t in s.temps_c]
    for i in range(0, len(temps), 4):
        chunk = temps[i: i + 4] + [TEMP_NOT_PRESENT] * (4 - len(temps[i: i + 4]))
        msgs.append((base + 4 + i // 4, struct.pack("<4h", *chunk)))
    msgs.append((base + 8, struct.pack("<Ii", max(0, int(round(s.pack_v * 1000))),
                                       int(round(s.current_a * 1000)))))
    msgs.append((base + 10, struct.pack("<IB3x", s.mcu_time_ms & 0xFFFFFFFF, s.seq & 0xFF)))
    soc_raw = SOC_NOT_AVAILABLE if s.mcu_soc is None else int(round(s.mcu_soc * 100))
    msgs.append((base + 9, struct.pack("<HHHBB", s.balance_mask & 0xFFFF, s.status & 0xFFFF,
                                       soc_raw & 0xFFFF, len(s.cell_v), len(s.temps_c))))
    return msgs


class CanAssembler:
    """CAN mesajlarını toplayıp BASE+9 geldiğinde Snapshot üretir."""

    def __init__(self, base: int = DEFAULT_CAN_BASE_ID) -> None:
        self.base = base
        self.parts: Dict[int, bytes] = {}
        self.snapshots_ok = 0
        self.incomplete = 0

    def feed(self, arb_id: int, data: bytes) -> Optional[Snapshot]:
        off = arb_id - self.base
        if off < 0 or off > 10:
            return None
        self.parts[off] = bytes(data)
        if off != 9:
            return None
        try:
            bal, status, soc, n, m = struct.unpack("<HHHBB", self.parts[9])
            cells: List[float] = []
            for i in range((n + 3) // 4):
                cells += [c / 1000.0 for c in struct.unpack("<4H", self.parts[i])]
            temps: List[float] = []
            for i in range((m + 3) // 4):
                temps += [_raw_to_temp(t) for t in struct.unpack("<4h", self.parts[4 + i])]
            pack_mv, cur_ma = struct.unpack("<Ii", self.parts[8])
            t_ms, seq = (0, 0)
            if 10 in self.parts:
                t_ms, seq = struct.unpack("<IB3x", self.parts[10])
        except (KeyError, struct.error):
            self.incomplete += 1
            self.parts.clear()
            return None
        self.parts.clear()
        self.snapshots_ok += 1
        return Snapshot(
            mcu_time_ms=t_ms, cell_v=cells[:n], temps_c=temps[:m],
            pack_v=pack_mv / 1000.0, current_a=cur_ma / 1000.0,
            balance_mask=bal, status=status,
            mcu_soc=None if soc == SOC_NOT_AVAILABLE else soc / 100.0, seq=seq,
        )
