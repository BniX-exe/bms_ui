"""CAN taşıması (python-can). USB-CAN adaptörleri: PCAN-USB (pcan),
CANable/CANtact (slcan veya gs_usb), Kvaser, IXXAT, Linux socketcan.
TMS570 tarafında DCAN1 kullanılır; mesaj eşlemesi protocol.py'de.
"""
from __future__ import annotations

from typing import List

from .. import protocol as P
from .base import Event, Transport, TransportError


class CanTransport(Transport):
    name = "CAN"

    def __init__(self, interface: str, channel: str, bitrate: int = 500000,
                 base_id: int = P.DEFAULT_CAN_BASE_ID) -> None:
        self.interface = interface
        self.channel = channel
        self.bitrate = bitrate
        self.base_id = base_id
        self.bus = None
        self.asm = P.CanAssembler(base_id)
        self.rx_count = 0

    def open(self) -> None:
        try:
            import can
        except ImportError as e:
            raise TransportError("python-can kurulu değil: pip install python-can") from e
        kwargs = dict(interface=self.interface, channel=self.channel)
        if self.interface not in ("virtual", "socketcan", "udp_multicast"):
            kwargs["bitrate"] = self.bitrate
        try:
            self.bus = can.Bus(**kwargs)
        except Exception as e:
            raise TransportError(f"CAN açılamadı ({self.interface}/{self.channel}): {e}") from e

    def close(self) -> None:
        if self.bus:
            try:
                self.bus.shutdown()
            except Exception:
                pass
        self.bus = None

    def poll(self) -> List[Event]:
        if not self.bus:
            return []
        events: List[Event] = []
        for _ in range(500):
            try:
                msg = self.bus.recv(timeout=0)
            except Exception as e:
                raise TransportError(f"CAN okuma hatası: {e}") from e
            if msg is None:
                break
            if msg.is_extended_id or msg.is_remote_frame or msg.is_error_frame:
                continue
            self.rx_count += 1
            if msg.arbitration_id == self.base_id + P.CAN_ACK_OFFSET and len(msg.data) >= 2:
                events.append(("ack", (msg.data[0], msg.data[1])))
                continue
            snap = self.asm.feed(msg.arbitration_id, bytes(msg.data))
            if snap is not None:
                events.append(("snapshot", snap))
        return events

    def send_command(self, cmd: int, *args) -> None:
        if not self.bus:
            raise TransportError("Bağlı değil")
        import can
        data = P.encode_command_payload(cmd, *args).ljust(8, b"\x00")
        self.bus.send(can.Message(arbitration_id=self.base_id + P.CAN_CMD_OFFSET,
                                  data=data, is_extended_id=False))

    def stats(self) -> str:
        return (f"{self.interface}/{self.channel} @ {self.bitrate // 1000} kbit/s  "
                f"mesaj: {self.rx_count}  ölçüm: {self.asm.snapshots_ok}  eksik: {self.asm.incomplete}")
