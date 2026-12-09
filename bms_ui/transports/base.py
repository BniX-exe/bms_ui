"""Taşıma katmanı arayüzü.

Her taşıma (simülatör, seri, CAN) aynı arayüzü sunar; UI hangisinin
kullanıldığını bilmez. poll() UI zamanlayıcısından ~20 Hz çağrılır ve
engellemeyen (non-blocking) şekilde çalışmalıdır.
"""
from __future__ import annotations

from typing import List, Tuple

# Olay tipleri: ("snapshot", Snapshot) | ("text", str) | ("ack", (cmd, result))
Event = Tuple[str, object]


class TransportError(Exception):
    pass


class Transport:
    name = "taban"

    def open(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def poll(self) -> List[Event]:
        raise NotImplementedError

    def send_command(self, cmd: int, *args) -> None:
        raise NotImplementedError

    def stats(self) -> str:
        return ""
