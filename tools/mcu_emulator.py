"""TMS570 emülatörü: simüle MCU verisini GERÇEK seri/TCP/CAN yolundan yollar.

Donanım gelmeden arayüzün seri ve CAN yollarını uçtan uca test etmek için:

  1) TCP üzerinden (ek yazılım gerekmez, tüm işletim sistemleri):
       python tools/mcu_emulator.py --tcp 7000
     Arayüzde: Bağlantı = Seri port, Port = socket://localhost:7000

  2) Sanal COM port çifti üzerinden (Windows: com0com, Linux: socat):
       python tools/mcu_emulator.py --serial COM11
     Arayüzde: Seri port = COM10 (çiftin diğer ucu)

  3) CAN üzerinden (ör. iki USB-CAN adaptörü veya Linux vcan0):
       python tools/mcu_emulator.py --can socketcan vcan0
     Arayüzde: CAN, arayüz = socketcan, kanal = vcan0

Gerçek firmware ile aynı çerçeveyi üretir (docs/PROTOKOL.md) ve komutlara
ACK döner; firmware yazılırken referans olarak da kullanılabilir.
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bms_ui import protocol as P          # noqa: E402
from bms_ui.sim_mcu import PROFILES, SimMcu  # noqa: E402


def run_stream(write, read, sim: SimMcu, speed: float) -> None:
    """Bayt akışı tabanlı (seri/TCP) döngü."""
    parser = P.FrameParser()
    next_t = time.monotonic()
    while True:
        data = read()
        if data is None:
            return
        for fr in parser.feed(data):
            if fr.ftype == P.TYPE_CMD:
                try:
                    cmd, args = P.decode_command_payload(fr.payload)
                    res = sim.handle_command(cmd, args)
                except (ValueError, IndexError):
                    cmd, res = fr.payload[0] if fr.payload else 0, 1
                write(P.build_frame(P.TYPE_ACK, bytes([cmd, res])))
                print(f"komut 0x{cmd:02X} -> sonuç {res}")
        now = time.monotonic()
        if now >= next_t:
            next_t += sim.period_ms / 1000.0
            snap = sim.step(sim.period_ms / 1000.0 * speed)
            out = P.build_frame(P.TYPE_MEASUREMENT, P.encode_measurement_payload(snap), snap.seq)
            while sim.text_queue:
                out += P.build_frame(P.TYPE_TEXT, sim.text_queue.pop(0).encode("utf-8"))
            write(out)
        time.sleep(0.005)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--tcp", type=int, metavar="PORT")
    g.add_argument("--serial", metavar="PORT")
    g.add_argument("--can", nargs=2, metavar=("ARAYUZ", "KANAL"))
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--bitrate", type=int, default=500000)
    ap.add_argument("--base-id", type=lambda x: int(x, 0), default=P.DEFAULT_CAN_BASE_ID)
    ap.add_argument("--profile", choices=list(PROFILES), default="pulse")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--cells", type=int, default=8)
    ap.add_argument("--temps", type=int, default=4)
    a = ap.parse_args()

    sim = SimMcu(a.cells, a.temps)
    sim.set_profile(a.profile)

    if a.tcp:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", a.tcp))
        srv.listen(1)
        while True:
            print(f"TCP {a.tcp} dinleniyor... arayüzde port: socket://localhost:{a.tcp}")
            conn, addr = srv.accept()
            conn.setblocking(False)
            print("bağlandı:", addr)

            def read():
                try:
                    d = conn.recv(4096)
                    return d if d else None
                except BlockingIOError:
                    return b""
                except OSError:
                    return None

            def write(b):
                try:
                    conn.sendall(b)
                except OSError:
                    pass

            run_stream(write, read, sim, a.speed)
            conn.close()
            print("bağlantı kapandı")

    elif a.serial:
        import serial
        ser = serial.serial_for_url(a.serial, baudrate=a.baud, timeout=0)
        print(f"{a.serial} @ {a.baud} üzerinden gönderiliyor")
        run_stream(ser.write, lambda: ser.read(4096), sim, a.speed)

    else:
        import can
        kw = dict(interface=a.can[0], channel=a.can[1])
        if a.can[0] not in ("virtual", "socketcan", "udp_multicast"):
            kw["bitrate"] = a.bitrate
        bus = can.Bus(**kw)
        print(f"CAN {a.can[0]}/{a.can[1]} taban ID 0x{a.base_id:X}")
        next_t = time.monotonic()
        while True:
            msg = bus.recv(timeout=0.005)
            if msg and msg.arbitration_id == a.base_id + P.CAN_CMD_OFFSET:
                try:
                    cmd, args = P.decode_command_payload(bytes(msg.data))
                    res = sim.handle_command(cmd, args)
                except (ValueError, IndexError):
                    cmd, res = msg.data[0], 1
                bus.send(can.Message(arbitration_id=a.base_id + P.CAN_ACK_OFFSET,
                                     data=bytes([cmd, res, 0, 0, 0, 0, 0, 0]), is_extended_id=False))
                print(f"komut 0x{cmd:02X} -> sonuç {res}")
            if time.monotonic() >= next_t:
                next_t += sim.period_ms / 1000.0
                snap = sim.step(sim.period_ms / 1000.0 * a.speed)
                for arb, data in P.snapshot_to_can(snap, a.base_id):
                    bus.send(can.Message(arbitration_id=arb, data=data, is_extended_id=False))
                sim.text_queue.clear()   # CAN'de metin mesajı yok


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
