"""firmware/bms_link.c ile Python protokolünün birebir uyumunu test eder.
gcc yoksa atlanır.   python tests/test_firmware_compat.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from bms_ui import protocol as P  # noqa: E402


def test_firmware_matches_python():
    cc = shutil.which("gcc") or shutil.which("cc")
    if not cc:
        print("gcc yok, atlandı")
        return
    exe = os.path.join(tempfile.mkdtemp(), "fwtest")
    subprocess.check_call([cc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-o", exe,
                           os.path.join(ROOT, "tests", "fw_host_test.c"),
                           os.path.join(ROOT, "firmware", "bms_link.c")])
    cmd = P.build_frame(P.TYPE_CMD, P.encode_command_payload(P.CMD_SET_BALANCE_MASK, 0x81), 5)
    out = subprocess.run([exe], input=b"00AA" + cmd.hex().upper().encode() + b"\n",
                         capture_output=True, check=True).stdout.decode().splitlines()
    d = dict()
    cans = []
    for line in out:
        k, v = line.split(" ", 1)
        if k == "CAN":
            i, data = v.split()
            cans.append((int(i, 16), bytes.fromhex(data)))
        else:
            d[k] = v
    assert d["CRC"] == "29B1"
    # C'nin ürettiği ölçüm çerçevesi Python'da çözülmeli
    frames = P.FrameParser().feed(bytes.fromhex(d["MEAS"]))
    assert len(frames) == 1 and frames[0].seq == 7
    s = P.decode_measurement_payload(frames[0].payload)
    assert s.cell_v[0] == 3.7 and s.cell_v[7] == 3.707 and s.current_a == -1.234
    assert s.temps_c[1] == 26.5 and s.temps_c[3] == -3.2 and s.temps_c[2] != s.temps_c[2]
    # Python'un ürettiğiyle bayt bayt aynı olmalı
    assert bytes.fromhex(d["MEAS"]) == P.build_frame(P.TYPE_MEASUREMENT, P.encode_measurement_payload(s), 7)
    # CAN
    asm = P.CanAssembler()
    res = [asm.feed(i, data) for i, data in cans]
    assert res[-1] is not None and res[-1].cell_v == s.cell_v and res[-1].seq == 7
    # Komut çözme + ACK
    assert d["LASTCMD"] == "02"
    ack = P.FrameParser().feed(bytes.fromhex(d["ACK"]))
    assert ack[0].ftype == P.TYPE_ACK and ack[0].payload == bytes([2, 0])
    # Örnek entegrasyon dosyası da derlenebilmeli (HALCoGen'siz mod)
    subprocess.check_call([cc, "-std=c99", "-Wall", "-Wextra", "-DBMS_HOST_TEST", "-c", "-o",
                           exe + ".o", os.path.join(ROOT, "firmware", "bms_link_example.c"),
                           "-I", os.path.join(ROOT, "firmware")])


if __name__ == "__main__":
    test_firmware_matches_python()
    print("OK  test_firmware_matches_python")
