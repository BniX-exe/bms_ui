"""bq76PL455EVM bağlantı tanı aracı. Adım adım dener, her adımda ham TX/RX yazar.

    python tools/bq_tani.py /dev/cu.usbserial-XXXX      (macOS)
    python tools/bq_tani.py COM5                        (Windows)

Çıktının tamamını kopyalayıp paylaşın. Dengeleme açmaz, EEPROM'a yazmaz.
Adım 6 cihaza SOFT_RESET gönderir (güç kesilmez, RAM ayarları sıfırlanır).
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

    def rd(reg: int, nb: int, label: str) -> int:
        d = txrx(BQ.read_reg(0, reg, nb), label=f"{label} (0x{reg:02X}) oku")
        return int.from_bytes(d, "big") if len(d) == nb else -1

    def faults(title: str) -> None:
        print(f"    --- {title} ---")
        fs = rd(BQ.REG_FAULT_SUM, 2, "FAULT_SUM")
        if fs >= 0:
            print(f"    FAULT_SUM = 0x{fs:04X}: " + ("; ".join(BQ.decode_fault_sum(fs)) or "arıza yok"))
        v = rd(BQ.REG_FAULT_2UV, 2, "FAULT_2UV")
        if v >= 0:
            print(f"    FAULT_2UV kanallar: {BQ.cells_from_mask(v)}")
        v = rd(BQ.REG_FAULT_SYS, 1, "FAULT_SYS")
        if v >= 0:
            print(f"    FAULT_SYS: {BQ.decode_bits(v, BQ.FAULT_SYS_BITS)}")
        v = rd(BQ.REG_FAULT_DEV, 2, "FAULT_DEV")
        if v >= 0:
            print(f"    FAULT_DEV: {BQ.decode_bits(v, BQ.FAULT_DEV_BITS)}")
        for reg, nb, name in ((BQ.REG_DEVCONFIG, 1, "DEVCONFIG"), (BQ.REG_NCHAN, 1, "NCHAN"),
                              (BQ.REG_STATUS, 1, "STATUS"), (BQ.REG_MASK_DEV, 2, "MASK_DEV")):
            v = rd(reg, nb, name)
            if v >= 0:
                print(f"    {name} = 0x{v:0{nb * 2}X}")

    print("[5] Mevcut durum (bir şey değiştirmeden)")
    faults("önce")

    print("[6] SOFT_RESET + otomatik adresleme (DEVCONFIG = 0x10: kilitli arıza, karşılaştırıcı açık)")
    ser.write(BQ.write_reg(0, BQ.REG_DEV_CNTRL, BQ.DEV_CNTRL_SOFT_RESET, 1, broadcast=True))
    time.sleep(0.05)
    try:
        ser.send_break(0.001)
    except Exception:
        pass
    time.sleep(0.02)
    for fr in (BQ.write_reg(0, BQ.REG_DEVCONFIG, BQ.DEVCONFIG_VALUE, 1, broadcast=True),
               BQ.write_reg(0, BQ.REG_DEV_CNTRL, BQ.DEV_CNTRL_AUTO_ADDRESS, 1, broadcast=True),
               BQ.write_reg(0, BQ.REG_ADDR, 0, 1, broadcast=True)):
        print("      TX", hx(fr))
        ser.write(fr)
        time.sleep(0.01)
    addr = txrx(BQ.read_reg(0, BQ.REG_ADDR, 1), label="adres 0 oku")
    txrx(BQ.read_reg(0, BQ.REG_COMCONFIG, 2), label="COMCONFIG (0x10) oku")
    faults("reset sonrası, yapılandırmadan önce")

    print("[7] 8 hücre + 4 AUX yapılandırma, CSUM eşitleme, arıza temizleme")
    for fr in (BQ.write_reg(0, BQ.REG_MASK_DEV, 0x8000, 2), BQ.write_reg(0, BQ.REG_NCHAN, 8, 1),
               BQ.write_reg(0, BQ.REG_SMPL_DLY1, 0, 1), BQ.write_reg(0, BQ.REG_CELL_SPER, 0xBC, 1),
               BQ.write_reg(0, BQ.REG_OVERSMPL, 0, 1),
               BQ.write_reg(0, BQ.REG_CHANNELS, BQ.channels_value(8, 4), 4),
               BQ.write_reg(0, BQ.REG_COMP_UV, BQ.comp_uv_code(2.80), 1),
               BQ.write_reg(0, BQ.REG_COMP_OV, BQ.comp_ov_code(4.25), 1)):
        print("      TX", hx(fr))
        ser.write(fr)
        time.sleep(0.01)
    rslt = rd(BQ.REG_CSUM_RSLT, 4, "CSUM_RSLT")
    if rslt >= 0:
        ser.write(BQ.write_reg(0, BQ.REG_CSUM, rslt, 4))   # yalnız RAM, EEPROM'a yazılmaz
        time.sleep(0.01)
    ser.write(BQ.write_reg(0, BQ.REG_FAULT_SUM, 0xFFC0, 2))
    time.sleep(0.01)
    ser.write(BQ.write_reg(0, BQ.REG_STATUS, 0x38, 1))
    time.sleep(0.01)
    data = txrx(BQ.sample_command(0), label="örnekle ve gönder")
    if len(data) >= 24:
        cells, aux = BQ.decode_samples(data, 8, 4)
        print("    Hücreler [V]:", " ".join(f"{v:.3f}" for v in cells))
        print("    AUX [V]:     ", " ".join(f"{v:.3f}" for v in aux))
    elif data:
        print(f"    Beklenenden farklı uzunlukta veri: {len(data)} bayt")
    faults("temizleme sonrası")

    print("[8] Kablolama: 16 hücre girişi + VMODULE (TOP) ölçümü (geçici, sonra SOFT_RESET)")
    for fr in (BQ.write_reg(0, BQ.REG_NCHAN, 16, 1), BQ.write_reg(0, BQ.REG_TSTCONFIG, 0x0001, 2),
               BQ.write_reg(0, BQ.REG_CHANNELS, 0xFFFF0000 | BQ.CHANNELS_MODULE, 4)):
        ser.write(fr)
        time.sleep(0.01)
    data = txrx(BQ.sample_command(0), label="16 hücre + VMODULE örnekle")
    if len(data) >= 34:
        vals = [int.from_bytes(data[2 * i: 2 * i + 2], "big") * BQ.ADC_FULL_SCALE_V / 65535 for i in range(17)]
        cells16 = list(reversed(vals[:16]))
        vmod = vals[16] * BQ.VMODULE_SCALE
        print("    H1-H16 [V]:", " ".join(f"{v:.3f}" for v in cells16))
        print(f"    VMODULE = {vmod:.2f} V")
        for line in BQ.check_unused_inputs(cells16, 8, vmod):
            print("    " + line)
    ser.write(BQ.write_reg(0, BQ.REG_TSTCONFIG, 0x0000, 2))
    time.sleep(0.01)
    ser.write(BQ.write_reg(0, BQ.REG_DEV_CNTRL, BQ.DEV_CNTRL_SOFT_RESET, 1, broadcast=True))
    time.sleep(0.05)
    print("    Cihaz SOFT_RESET ile varsayılana döndürüldü (arayüz bağlanınca yeniden yapılandırır).")
    if not addr:
        print("\nSONUÇ: Cihaz yanıt vermedi. Kontrol: EVM beslemesi (hücreler/harici), SW2=SINGLE, "
              "kablo J3 yönü (TX/RX), TI GUI kapalı mı, doğru port mu.")
    ser.close()


if __name__ == "__main__":
    main()
