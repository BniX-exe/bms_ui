"""Simülatör taşıması.

Gerçekçi olsun diye simüle MCU'nun ürettiği ölçümler önce UART çerçevesine
kodlanır, sonra gerçek seri taşımadaki FrameParser ile çözülür. Böylece
simülatörde çalışan her şey protokolü de uçtan uca test etmiş olur.
"""
from __future__ import annotations

import time
from typing import List

from .. import protocol as P
from ..sim_mcu import SimMcu
from .base import Event, Transport


class SimulatorTransport(Transport):
    name = "Simülatör"

    def __init__(self, sim: SimMcu, speed: float = 1.0) -> None:
        self.sim = sim
        self.speed = speed
        self.parser = P.FrameParser()
        self._last = 0.0
        self._acc = 0.0
        self._open = False
        self._dropout_until = 0.0

    def open(self) -> None:
        self._open = True
        self._last = time.monotonic()
        self._acc = 0.0

    def close(self) -> None:
        self._open = False

    def _mcu_tx(self) -> bytes:
        """MCU tarafı: bekleyen çıktıları bayt akışı olarak üret."""
        out = bytearray()
        now = time.monotonic()
        dt_real = now - self._last
        self._last = now
        self._acc += dt_real
        period = self.sim.period_ms / 1000.0
        n_steps = 0
        while self._acc >= period and n_steps < 50:
            self._acc -= period
            n_steps += 1
            snap = self.sim.step(period * self.speed)
            if not self.sim.faults.comm_dropout:
                out += P.build_frame(P.TYPE_MEASUREMENT, P.encode_measurement_payload(snap), snap.seq)
        if n_steps >= 50:
            self._acc = 0.0
        while self.sim.text_queue:
            out += P.build_frame(P.TYPE_TEXT, self.sim.text_queue.pop(0).encode("utf-8"))
        return bytes(out)

    def poll(self) -> List[Event]:
        if not self._open:
            return []
        events: List[Event] = []
        for fr in self.parser.feed(self._mcu_tx()):
            if fr.ftype == P.TYPE_MEASUREMENT:
                events.append(("snapshot", P.decode_measurement_payload(fr.payload, fr.seq)))
            elif fr.ftype == P.TYPE_TEXT:
                events.append(("text", fr.payload.decode("utf-8", "replace")))
            elif fr.ftype == P.TYPE_ACK:
                events.append(("ack", (fr.payload[0], fr.payload[1])))
        return events

    def send_command(self, cmd: int, *args) -> None:
        # PC -> MCU: çerçeveyi kodla, "MCU" tarafında çöz, uygula, ACK üret
        frame = P.build_frame(P.TYPE_CMD, P.encode_command_payload(cmd, *args))
        mcu_parser = P.FrameParser()
        for fr in mcu_parser.feed(frame):
            c, a = P.decode_command_payload(fr.payload)
            result = self.sim.handle_command(c, a)
            ack = P.build_frame(P.TYPE_ACK, bytes([c, result]))
            # ACK bir sonraki poll'da gelecek
            self.parser.buf += ack

    def stats(self) -> str:
        return (f"çerçeve: {self.parser.frames_ok}  CRC hatası: {self.parser.crc_errors}"
                f"  hız: {self.speed:g}x")
