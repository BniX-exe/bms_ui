"""bq76PL455EVM bağlantı tanı aracı. Adım adım dener, her adımda ham TX/RX yazar.

    python tools/bq_tani.py /dev/cu.usbserial-XXXX      (macOS)
    python tools/bq_tani.py COM5                        (Windows)

Çıktının tamamını kopyalayıp paylaşın. Dengeleme açmaz, EEPROM'a yazmaz.
"""
from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bms_ui import bq76pl455 as BQ  # noqa: E402


def hx(b: bytes) -> str:
    return b.hex(" ").upper() or "(boş)"


def main() -> None:
    if len(sys.argv) < 2:
        from bms_ui.transports.serial_transport import list_serial_ports
        print("Kullanım: python tools/bq_tani.py PORT [baud]")
        print("Bulunan portlar:", ", ".join(list_serial_ports()) or "yok")
        return
    import serial
    port = sys.argv[1]
    baud = int(sys.argv[2]) if len(sys.argv) > 2 else 250000
    ser = serial.serial_for_url(port, baudrate=baud, timeout=0.05)
    print(f"[1] Port açıldı: {port} @ {baud}")
    try:
        print(f"    CTS (nFAULT, True=arıza aktif) = {ser.cts}, DSR = {ser.dsr}")
    except Exception as e:
        print("    modem hatları okunamadı:", e)

    def txrx(frame: bytes, wait: float = 0.3, label: str = "") -> bytes:
        ser.reset_input_buffer()
        ser.write(frame)
        buf = bytearray()
        t_end = time.monotonic() + wait
        while time.monotonic() < t_end:
            buf += ser.read(256)
        r = BQ.find_response(bytes(buf))
        ok = "GEÇERLİ YANIT" if r else "yanıt yok/geçersiz"
        print(f"    {label}\n      TX {hx(frame)}\n      RX {hx(bytes(buf))}  -> {ok}"
              + (f", veri {hx(r[0])}" if r else ""))
        return r[0] if r else b""

    print("[2] Hiçbir şey göndermeden 0.5 s dinleme (cihaz kendiliğinden bir şey yolluyor mu?)")
    time.sleep(0.5)
    print("    RX", hx(ser.read(4096)))

    print("[3] Uyandırma/sıfırlama YAPMADAN adres 0..3 okunuyor")
    for d in range(4):
        if txrx(BQ.read_reg(d, BQ.REG_ADDR, 1), label=f"adres {d} oku"):
            break

    print("[4] WAKE darbesi (RTS) + haberleşme reset (break)")
    for rts_first in (True, False):
        try:
            ser.rts = rts_first
            time.sleep(0.01)
            ser.rts = not rts_first
            time.sleep(0.01)
            print(f"    RTS {rts_first} -> {not rts_first}")
        except Exception as e:
            print("    RTS ayarlanamadı:", e)
        try:
            ser.send_break(0.001)
        except Exception as e:
            print("    break gönderilemedi:", e)
        time.sleep(0.05)
        if txrx(BQ.read_reg(0, BQ.REG_ADDR, 1), label="adres 0 oku"):
            break

    print("[5] Otomatik adresleme (TI SLVA617 sırası) ve adres okuma")
    for fr in (BQ.write_reg(0, 0x51, 0x38, 1, broadcast=True),
               BQ.write_reg(0, 0x52, 0xFFC0, 2, broadcast=True),
               BQ.write_reg(0, BQ.REG_DEVCONFIG, 0x19, 1, broadcast=True),
               BQ.write_reg(0, BQ.REG_DEV_CNTRL, 0x08, 1, broadcast=True),
               BQ.write_reg(0, BQ.REG_ADDR, 0, 1, broadcast=True)):
        print("      TX", hx(fr))
        ser.write(fr)
        time.sleep(0.01)
    addr = txrx(BQ.read_reg(0, BQ.REG_ADDR, 1), label="adres 0 oku")
    txrx(BQ.read_reg(0, BQ.REG_STATUS, 1), label="STATUS (0x51) oku")
    txrx(BQ.read_reg(0, BQ.REG_FAULT_SUM, 2), label="FAULT_SUM (0x52) oku")
    txrx(BQ.read_reg(0, BQ.REG_COMCONFIG, 2), label="COMCONFIG (0x10) oku")

    print("[6] 8 hücre + 4 AUX örnekleme")
    for fr in (BQ.write_reg(0, BQ.REG_SMPL_DLY1, 0, 1), BQ.write_reg(0, BQ.REG_CELL_SPER, 0xBC, 1),
               BQ.write_reg(0, BQ.REG_OVERSMPL, 0, 1), BQ.write_reg(0, BQ.REG_NCHAN, 8, 1),
               BQ.write_reg(0, BQ.REG_CHANNELS, BQ.channels_value(8, 4), 4)):
        print("      TX", hx(fr))
        ser.write(fr)
        time.sleep(0.01)
    data = txrx(BQ.sample_command(0), label="örnekle ve gönder")
    if len(data) >= 24:
        cells, aux = BQ.decode_samples(data, 8, 4)
        print("    Hücreler [V]:", " ".join(f"{v:.3f}" for v in cells))
        print("    AUX [V]:     ", " ".join(f"{v:.3f}" for v in aux))
    elif data:
        print(f"    Beklenenden farklı uzunlukta veri: {len(data)} bayt")
    if not addr:
        print("\nSONUÇ: Cihaz yanıt vermedi. Kontrol: EVM beslemesi (hücreler/harici), SW2=SINGLE, "
              "kablo J3 yönü (TX/RX), TI GUI kapalı mı, doğru port mu.")
    ser.close()


if __name__ == "__main__":
    main()
