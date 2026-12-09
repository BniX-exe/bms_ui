"""bq76PL455 doğrudan mod testleri. Çerçeveler TI SLVA617'deki örneklerdir."""
import os
import socket
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from bms_ui import bq76pl455 as BQ  # noqa: E402
from bms_ui import protocol as P  # noqa: E402

SLVA617 = {
    "F2 10 10E0 3F35": lambda: BQ.write_reg(0, 0x10, 0x10E0, 2, broadcast=True),
    "F1 0E 10 545F": lambda: BQ.write_reg(0, 0x0E, 0x10, 1, broadcast=True),
    "F1 0C 08 5535": lambda: BQ.write_reg(0, 0x0C, 0x08, 1, broadcast=True),
    "81 00 0A 00 2E9C": lambda: BQ.read_reg(0, 0x0A, 1),
    "92 01 10 1020 B5FC": lambda: BQ.write_reg(1, 0x10, 0x1020, 2),
    "91 02 3D 00 9DAC": lambda: BQ.write_reg(2, 0x3D, 0x00, 1),
    "81 02 51 00 B46C": lambda: BQ.read_reg(2, 0x51, 1),
}


def test_frames_match_ti_examples():
    for hexstr, fn in SLVA617.items():
        assert fn() == bytes.fromhex(hexstr.replace(" ", "")), hexstr


def test_response_parse():
    data, used = BQ.parse_response(bytes.fromhex("0001C1C0"))
    assert data == b"\x01" and used == 4
    assert BQ.parse_response(bytes.fromhex("0001C1"))[0] is None


def test_decode_order_and_ntc():
    raw = b"".join(int(v / 5 * 65535).to_bytes(2, "big") for v in [3.8, 3.7, 2.5, 1.0])  # H2,H1,AUX1,AUX0
    cells, aux = BQ.decode_samples(raw, 2, 2)
    assert round(cells[0], 2) == 3.7 and round(cells[1], 2) == 3.8
    assert round(aux[0], 2) == 1.0 and round(aux[1], 2) == 2.5
    v = BQ.ntc_voltage(40.0, 5.0, 10000, 10000, 3435)
    assert abs(BQ.ntc_temperature(v, 5.0, 10000, 10000, 3435) - 40.0) < 1e-6
    assert BQ.channels_value(8, 4) == 0x00FF0F00


def _serve_emulator(**kw):
    from bq_emulator import BqDevice
    from bms_ui.sim_mcu import SimMcu
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    dev = BqDevice(SimMcu(), 1.0, **kw)

    def serve():
        conn, _ = srv.accept()
        conn.settimeout(0.2)
        while True:
            try:
                d = conn.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not d:
                break
            r = dev.feed(d)
            if r:
                conn.sendall(r)

    threading.Thread(target=serve, daemon=True).start()
    return dev, port


def _collect(t, seconds, want_snaps, on_snap=None):
    snaps, texts = [], []
    t_end = time.time() + seconds
    while time.time() < t_end and len(snaps) < want_snaps:
        for k, e in t.poll():
            (snaps if k == "snapshot" else texts).append(e)
        if on_snap:
            on_snap(snaps)
        time.sleep(0.02)
    return snaps, texts


def _emu_write(dev, reg, val, nb, broadcast=False):
    dev.feed(BQ.write_reg(0, reg, val, nb, broadcast=broadcast))


def _emu_read(dev, reg, nb):
    data, _ = BQ.parse_response(dev.feed(BQ.read_reg(0, reg, nb)))
    return int.from_bytes(data, "big")


def test_emulator_reproduces_old_init_stuck_cmpuv():
    """Eski (TI SLVA617 örneği) sıra: arıza varken DEVCONFIG 0x19 ile unlatched moda
    geçilince 9-16 kanallarının CMPUV bitleri takılı kalır, temizleme işe yaramaz."""
    from bq_emulator import BqDevice
    from bms_ui.sim_mcu import SimMcu
    dev = BqDevice(SimMcu(), faults=True)
    assert _emu_read(dev, BQ.REG_FAULT_SUM, 2) == 0x0980     # açılış: CMPUV + SYS + CHIP
    assert _emu_read(dev, BQ.REG_FAULT_2UV, 2) == 0xFF00
    _emu_write(dev, BQ.REG_STATUS, 0x38, 1, True)
    _emu_write(dev, BQ.REG_FAULT_SUM, 0xFFC0, 2, True)
    _emu_write(dev, BQ.REG_DEVCONFIG, 0x19, 1, True)
    _emu_write(dev, BQ.REG_NCHAN, 8, 1)
    _emu_write(dev, BQ.REG_MASK_DEV, 0x8000, 2)
    _emu_write(dev, BQ.REG_FAULT_SUM, 0xFFC0, 2)
    fs = _emu_read(dev, BQ.REG_FAULT_SUM, 2)
    assert fs & 0x0800 and fs & 0x0080, hex(fs)               # CMPUV ve CHIP kalıyor
    assert _emu_read(dev, BQ.REG_FAULT_2UV, 2) == 0xFF00


def test_comp_threshold_codes():
    assert BQ.comp_uv_code(2.80) == 0xA8 and abs(BQ.comp_uv_volts(0xA8) - 2.80) < 1e-9
    assert BQ.comp_ov_code(4.25) == 0xB4 and abs(BQ.comp_ov_volts(0xB4) - 4.25) < 1e-9
    assert BQ.comp_uv_code(0.0) == 0 and BQ.comp_uv_code(9.0) == 0xFE
    assert BQ.decode_bits(0x80, BQ.FAULT_SYS_BITS).startswith("SYS_RESET")


def test_vp_clamp_hint():
    h = BQ.fault_sys_hints(0x01, 4.97)
    assert len(h) == 2 and "VP_CLAMP" in h[0] and "VP ≈ 4.97 V" in h[1]
    assert BQ.fault_sys_hints(0x80) == []           # SYS_RESET açıklama gerektirmez
    assert len(BQ.fault_sys_hints(0x01, 5.0)) == 1  # tavanda: VP tahmini yapılamaz


def test_check_unused_inputs():
    good = [3.9] * 8 + [0.006] * 8
    r = BQ.check_unused_inputs(good, 8, 31.2)
    assert "doğru" in r[0] and "bağlı" in r[1]
    r = BQ.check_unused_inputs([3.9] * 8 + [1.2] + [0.0] * 7, 8, 12.0)
    assert "boşta" in r[0] and "kontrol" in r[1]


def _fault_log(**kw):
    from bms_ui.transports.bq_direct import BqDirectTransport
    dev, port = _serve_emulator(**kw)
    t = BqDirectTransport(f"socket://127.0.0.1:{port}", n_cells=8, n_aux=4, period_ms=100)
    t.open()
    snaps, texts = _collect(t, 4, 4)
    t.close()
    return dev, snaps, "\n".join(str(x) for x in texts)


def test_bq_direct_clears_power_up_faults_and_slow_wake():
    dev, snaps, log = _fault_log(faults=True, deaf_frames=6)
    assert "2. uyandırma" in log, log
    assert "FAULT_SUM = 0x0000 (arıza yok)" in log, log
    assert "Doğrulandı: DEVCONFIG=0x10 NCHAN=8" in log and "UV 2.800 V" in log, log
    assert snaps and not snaps[-1].status & (1 << 1)             # nFAULT yok
    assert dev.regs[BQ.REG_CSUM] == dev.regs[BQ.REG_CSUM_RSLT]


def test_bq_direct_recovers_device_stuck_from_old_init():
    dev, snaps, log = _fault_log(stuck=True)
    assert dev.resets >= 1                                        # SOFT_RESET gönderildi
    assert "FAULT_SUM = 0x0000 (arıza yok)" in log, log
    assert snaps and not snaps[-1].status & (1 << 1)


def test_bq_direct_reports_real_low_cell():
    """Gerçek düşük gerilimli hücre hâlâ CMPUV olarak raporlanmalı (H3 = 2.5 V)."""
    from bms_ui.transports.bq_direct import BqDirectTransport
    from bq_emulator import BqDevice
    orig = BqDevice._cell_voltages
    BqDevice._cell_voltages = lambda self: [2.5 if i == 2 else v for i, v in enumerate(orig(self))]
    try:
        dev, port = _serve_emulator()
        t = BqDirectTransport(f"socket://127.0.0.1:{port}", n_cells=8, n_aux=4, period_ms=100)
        t.open()
        snaps, texts = _collect(t, 3, 4)
        t.send_command(P.CMD_CLEAR_FAULTS)
        s2, t2 = _collect(t, 2, 4)
        t.close()
    finally:
        BqDevice._cell_voltages = orig
    log = "\n".join(str(x) for x in texts + t2)
    assert "CMPUV" in log and "kanallar: H3" in log, log
    assert "Arıza temizleme gönderildi" in log
    assert (snaps + s2)[-1].status & (1 << 1)                    # koşul sürüyor -> arıza kalır


def test_bq_direct_transport_with_emulator():
    from bms_ui.transports.bq_direct import BqDirectTransport
    dev, port = _serve_emulator()
    t = BqDirectTransport(f"socket://127.0.0.1:{port}", n_cells=8, n_aux=4, period_ms=100)
    t.open()
    snaps, texts = [], []
    t_end = time.time() + 3
    sent = False
    while time.time() < t_end and len(snaps) < 8:
        for k, e in t.poll():
            (snaps if k == "snapshot" else texts).append(e)
        if len(snaps) >= 2 and not sent:
            t.send_command(P.CMD_SET_BALANCE_MASK, 0x05)
            sent = True
        time.sleep(0.02)
    t.close()
    assert len(snaps) >= 5, texts
    s = snaps[-1]
    assert len(s.cell_v) == 8 and 3.0 < s.cell_v[0] < 4.3
    assert 15 < s.temps_c[0] < 40
    assert s.balance_mask == 0x05
    time.sleep(0.2)
    assert dev.sim.manual_mask == 0      # bağlantı kesilince dengeleme kapatılır
    assert dev.crc_errors == 0
    assert any("adres 0" in str(x) for x in texts)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK ", name)
