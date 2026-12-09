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


def test_bq_direct_faults_and_slow_wake():
    from bms_ui.transports.bq_direct import BqDirectTransport
    dev, port = _serve_emulator(faults=True, deaf_frames=6)
    t = BqDirectTransport(f"socket://127.0.0.1:{port}", n_cells=8, n_aux=4, period_ms=100)
    t.open()
    snaps, texts = _collect(t, 4, 4)
    t.send_command(P.CMD_CLEAR_FAULTS)
    s2, t2 = _collect(t, 2, 4)
    t.close()
    log = "\n".join(str(x) for x in texts + t2)
    assert "2. uyandırma" in log, log
    assert "CMPUV" in log and "H9, H10" in log, log
    assert "CHIP" not in log.split("Yapılandırıldı")[-1], log   # init maskeyi yazınca CHIP gider
    assert snaps and snaps[-1].status & (1 << 1)                 # CMPUV sürüyor -> nFAULT
    assert "Arıza temizleme gönderildi" in log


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
