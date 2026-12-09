"""Çekirdek testleri:  python -m pytest tests   (veya python tests/test_core.py)"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bms_ui import protocol as P
from bms_ui.alarms import FAULT, WARN, AlarmManager
from bms_ui.config import Limits, ocv_to_soc, soc_to_ocv
from bms_ui.estimation import SocEstimator
from bms_ui.model import Snapshot
from bms_ui.sim_mcu import SimMcu
from bms_ui.transports.simulator import SimulatorTransport


def sample(n=8, m=4):
    return Snapshot(mcu_time_ms=123456, cell_v=[3.7 + i * 0.001 for i in range(n)],
                    temps_c=[25.0, 26.5, float("nan"), -3.2][:m] + [20.0] * max(0, m - 4),
                    pack_v=29.628, current_a=-1.234, balance_mask=0b00000100,
                    status=0x0100, mcu_soc=None, seq=7)


def test_crc_known_vector():
    # CRC-16/CCITT-FALSE("123456789") = 0x29B1
    assert P.crc16_ccitt(b"123456789") == 0x29B1


def test_measurement_roundtrip():
    s = sample()
    d = P.decode_measurement_payload(P.encode_measurement_payload(s), 7)
    assert d.cell_v == [round(v, 3) for v in s.cell_v]
    assert math.isnan(d.temps_c[2]) and d.temps_c[3] == -3.2
    assert d.pack_v == 29.628 and d.current_a == -1.234
    assert d.balance_mask == 4 and d.status == 0x100 and d.mcu_soc is None


def test_frame_parser_noise_and_split():
    s = sample()
    fr = P.build_frame(P.TYPE_MEASUREMENT, P.encode_measurement_payload(s), 9)
    bad = bytearray(fr)
    bad[10] ^= 0xFF  # bozuk çerçeve
    stream = b"\x00\xAA\x13" + bytes(bad) + fr + fr
    p = P.FrameParser()
    frames = []
    for i in range(0, len(stream), 5):  # parça parça gelsin
        frames += p.feed(stream[i:i + 5])
    assert len(frames) == 2 and p.crc_errors >= 1
    assert frames[0].seq == 9


def test_can_roundtrip():
    s = sample()
    asm = P.CanAssembler()
    out = None
    for arb, data in P.snapshot_to_can(s):
        assert len(data) == 8
        r = asm.feed(arb, data)
        if r:
            out = r
    assert out is not None
    assert out.cell_v == [round(v, 3) for v in s.cell_v]
    assert out.seq == 7 and out.mcu_time_ms == 123456


def test_command_roundtrip():
    for cmd, args in [(P.CMD_SET_BALANCE_MASK, (0x81,)), (P.CMD_SET_AUTO_BALANCE, (True, 15)),
                      (P.CMD_PING, ())]:
        c, a = P.decode_command_payload(P.encode_command_payload(cmd, *args))
        assert c == cmd and tuple(a) == tuple(args)


def test_ocv_inverse():
    for chem in ("NMC", "LFP"):
        for soc in (5, 33, 50, 95):
            assert abs(ocv_to_soc(soc_to_ocv(soc, chem), chem) - soc) < 0.01


def test_alarms():
    am = AlarmManager(Limits(), raise_count=1, clear_delay_s=0)
    s = sample()
    s.cell_v[4] = 4.30
    s.temps_c[0] = 55.0
    raised, _ = am.evaluate(s)
    keys = {a.key: a.level for a in raised}
    assert keys["ov_5"] == FAULT and keys["ot_1"] == WARN and "imb" in keys
    _, cleared = am.evaluate(sample())
    assert {a.key for a in cleared} >= {"ov_5", "ot_1"}
    raised, _ = am.evaluate(None, comm_lost=True)
    assert raised[0].key == "comm"


def test_alarm_debounce():
    am = AlarmManager(Limits(), raise_count=2, clear_delay_s=60)
    s = sample()
    s.cell_v[0] = 4.30
    assert am.evaluate(s)[0] == []          # ilk görülüşte açılmaz
    assert am.evaluate(s)[0][0].key == "ov_1"
    assert am.evaluate(sample())[1] == []   # hemen kapanmaz (gecikme)
    assert "ov_1" in am.active


def test_soc_coulomb_counting():
    est = SocEstimator(capacity_ah=2.5, chemistry="NMC")
    s = sample()
    s.current_a = -2.5
    s0 = est.update(s)
    s.mcu_time_ms += 18_000  # 18 s, 1C -> %0.5
    s1 = est.update(s)
    assert abs((s0 - s1) - 0.5) < 1e-6


def test_simulator_end_to_end():
    sim = SimMcu()
    t = SimulatorTransport(sim, speed=10)
    t.open()
    t._acc = 2.0  # 10 ölçümlük süre biriktir
    ev = t.poll()
    snaps = [e for k, e in ev if k == "snapshot"]
    assert len(snaps) >= 9
    assert len(snaps[0].cell_v) == 8 and 20 < snaps[-1].pack_v < 36
    t.send_command(P.CMD_SET_BALANCE_MASK, 0x0F)
    acks = [e for k, e in t.poll() if k == "ack"]
    assert acks and acks[0] == (P.CMD_SET_BALANCE_MASK, 0)
    assert sim.manual_mask == 0x0F and not sim.auto_balance


def test_sim_charge_cycle_terminates():
    sim = SimMcu()
    sim.set_profile("charge")
    for _ in range(int(4 * 3600 / 2)):
        s = sim.step(2.0)
        if sim.chg_fet_open:
            break
    assert sim.chg_fet_open
    assert max(s.cell_v) < 4.23


def test_serial_transport_loopback():
    from bms_ui.transports.serial_transport import SerialTransport
    t = SerialTransport("loop://", 115200)
    t.open()
    s = sample()
    t.ser.write(P.build_frame(P.TYPE_MEASUREMENT, P.encode_measurement_payload(s), 3)
                + P.build_frame(P.TYPE_TEXT, "merhaba".encode()))
    ev = t.poll()
    assert ev[0][0] == "snapshot" and ev[0][1].seq == 3
    assert ev[1] == ("text", "merhaba")
    t.close()


def test_can_transport_virtual():
    import can
    from bms_ui.transports.can_transport import CanTransport
    t = CanTransport("virtual", "bms_test")
    t.open()
    mcu = can.Bus(interface="virtual", channel="bms_test")
    for arb, data in P.snapshot_to_can(sample()):
        mcu.send(can.Message(arbitration_id=arb, data=data, is_extended_id=False))
    snaps = [e for k, e in t.poll() if k == "snapshot"]
    assert len(snaps) == 1 and snaps[0].n_cells == 8
    t.send_command(P.CMD_SET_BALANCE_MASK, 0x05)
    msg = mcu.recv(timeout=1)
    assert msg.arbitration_id == 0x110 and P.decode_command_payload(bytes(msg.data))[1] == (5,)
    mcu.shutdown()
    t.close()


def test_soh_estimates_aged_cell():
    from bms_ui.soh import SohEstimator
    sim = SimMcu()                       # H4 yaşlandırılmış: %85 kapasite, 1.6x R0
    est = SohEstimator(8, 2.5, 0.030, "NMC")
    sim.set_profile("pulse")
    for _ in range(600):
        est.update(sim.step(1.0))
    r_true = sim.cells[3].r0
    assert abs(est.r_ohm[3] - r_true) / r_true < 0.08
    sim.set_profile("cycle")
    for _ in range(3000):
        est.update(sim.step(6.0))
        if est.cap_updates:
            break
    assert est.cap_updates >= 1
    c_true = sim.cells[3].capacity_ah
    assert abs(est.cap_ah[3] - c_true) / c_true < 0.06
    assert est.weakest_cell() == 4 and est.pack_soh_cap < 92
    d = est.to_dict()
    est2 = SohEstimator(8, 2.5, 0.030, "NMC")
    est2.load_dict(d)
    assert est2.cap_ah == est.cap_ah


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK ", name)
