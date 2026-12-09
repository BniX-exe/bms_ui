"""USB-seri / UART taşıması (pyserial).

TMS570 LaunchPad'deki tek SCI bq76PL455'e ayrıldığı için PC bağlantısı
ya ayrı bir USB-UART dönüştürücüyle (ör. N2HET ile yazılımsal UART,
ya da bq76PL455 başka bir arayüze taşınırsa SCI) ya da CAN ile kurulur.
Bu sınıf çerçeve formatını bilir, fiziksel yolu bilmez.
"""
from __future__ import annotations

from typing import List

from .. import protocol as P
from .base import Event, Transport, TransportError


def list_serial_ports() -> List[str]:
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    ports = [p.device for p in list_ports.comports()]
    # macOS: aynı cihaz /dev/tty.* ve /dev/cu.* olarak görünür; PC tarafında cu.* kullanılmalı
    cu = {p.replace("/dev/cu.", "") for p in ports if p.startswith("/dev/cu.")}
    ports = [p for p in ports if not (p.startswith("/dev/tty.") and p.replace("/dev/tty.", "") in cu)]
    # USB-seri olanlar (FTDI, XDS100, usbserial) önce
    ports.sort(key=lambda p: (0 if any(k in p.lower() for k in ("usb", "com")) else 1, p))
    return ports


FTDI_VID = 0x0403


def ftdi_ports() -> List[str]:
    """FTDI USB-seri kabloların portları (VID 0x0403). Windows'ta port adı COMx
    olduğu için ada bakmak yetmez; macOS'ta /dev/cu.* tercih edilir."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    out = []
    for p in list_ports.comports():
        name = p.device.lower()
        if p.vid == FTDI_VID or "usbserial" in name or "ftdi" in name:
            if p.device.startswith("/dev/tty."):
                continue
            out.append(p.device)
    return sorted(out)


class SerialTransport(Transport):
    name = "TMS570 seri port"

    def __init__(self, port: str, baud: int = 115200) -> None:
        self.port = port
        self.baud = baud
        self.ser = None
        self.parser = P.FrameParser()
        self._seq = 0
        self.bytes_rx = 0

    def open(self) -> None:
        try:
            import serial
        except ImportError as e:
            raise TransportError("pyserial kurulu değil: pip install pyserial") from e
        if not self.port:
            raise TransportError("Seri port seçilmedi")
        try:
            # serial_for_url: "COM5", "/dev/ttyACM0" yanında "socket://host:port"
            # (tools/mcu_emulator.py --tcp) ve "loop://" (test) da çalışır
            self.ser = serial.serial_for_url(self.port, baudrate=self.baud, timeout=0,
                                             write_timeout=0.2)
        except Exception as e:  # serial.SerialException
            raise TransportError(f"{self.port} açılamadı: {e}") from e

    def close(self) -> None:
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None

    def poll(self) -> List[Event]:
        if not self.ser:
            return []
        try:
            # timeout=0 olduğundan read() engellemez, o an ne varsa döner
            data = self.ser.read(max(4096, self.ser.in_waiting))
            self.bytes_rx += len(data)
        except Exception as e:
            raise TransportError(f"Seri okuma hatası: {e}") from e
        events: List[Event] = []
        for fr in self.parser.feed(data):
            try:
                if fr.ftype == P.TYPE_MEASUREMENT:
                    events.append(("snapshot", P.decode_measurement_payload(fr.payload, fr.seq)))
                elif fr.ftype == P.TYPE_TEXT:
                    events.append(("text", fr.payload.decode("utf-8", "replace")))
                elif fr.ftype == P.TYPE_ACK and len(fr.payload) >= 2:
                    events.append(("ack", (fr.payload[0], fr.payload[1])))
            except ValueError as e:
                events.append(("text", f"Çözme hatası: {e}"))
        return events

    def send_command(self, cmd: int, *args) -> None:
        if not self.ser:
            raise TransportError("Bağlı değil")
        self._seq = (self._seq + 1) & 0xFF
        self.ser.write(P.build_frame(P.TYPE_CMD, P.encode_command_payload(cmd, *args), self._seq))

    def stats(self) -> str:
        p = self.parser
        return (f"{self.port} @ {self.baud}  çerçeve: {p.frames_ok}  CRC hatası: {p.crc_errors}"
                f"  atılan bayt: {p.bytes_dropped}")
