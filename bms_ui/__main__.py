"""Çalıştırma:  python -m bms_ui  [--sim] [--speed 10]"""
from __future__ import annotations

import argparse
import os
import sys


def _icon_path() -> str:
    """Pencere/Dock simgesi: paketlenmiş uygulamada PyInstaller klasöründe,
    geliştirmede BMS_ICON ortam değişkeninde."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        p = os.path.join(base, "icon.png")
        if os.path.exists(p):
            return p
    return os.environ.get("BMS_ICON", "")


def _selftest(app, win) -> int:
    """Paket doğrulaması (packaging/build.py, CI): dinamik yüklenen modüller
    pakette mi, pencere kurulabiliyor mu?"""
    import importlib

    from . import __version__
    from .transports import list_serial_ports
    mods = ["serial", "serial.urlhandler.protocol_socket", "serial.tools.list_ports",
            "can", "can.interfaces.pcan", "can.interfaces.slcan", "can.interfaces.virtual",
            "pyqtgraph", "numpy"]
    for m in mods:
        importlib.import_module(m)
    import serial
    s = serial.serial_for_url("loop://", baudrate=250000, timeout=0.1)
    s.write(b"\x01\x02")
    assert s.read(2) == b"\x01\x02"
    s.close()
    list_serial_ports()
    win.grab()
    _selftest_report(f"SELFTEST OK v{__version__} ({len(mods)} modül, pencere {win.width()}x{win.height()})")
    return 0


def _selftest_report(msg: str) -> None:
    """Windows'taki pencereli pakette stdout yoktur: sonucu dosyaya da yaz."""
    out = os.environ.get("BMS_SELFTEST_OUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    if sys.stdout is not None:
        print(msg, flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="BMS izleme arayüzü")
    ap.add_argument("--sim", action="store_true", help="Simülatörle hemen bağlan")
    ap.add_argument("--speed", type=int, default=None, help="Simülatör hız çarpanı (1,5,10,30,60,120)")
    ap.add_argument("--screenshot", metavar="PNG", help="(geliştirici) N saniye sonra ekran görüntüsü al ve çık")
    ap.add_argument("--after", type=float, default=20.0, help="--screenshot için bekleme süresi [s]")
    ap.add_argument("--selftest", action="store_true", help="(paketleme) modülleri ve pencereyi dene, çık")
    args = ap.parse_args()
    if args.selftest:
        try:
            return _run(args)
        except BaseException:   # pencereli pakette hata penceresi açılıp CI'ı kilitlemesin
            import traceback
            _selftest_report("SELFTEST HATA\n" + traceback.format_exc())
            return 1
    return _run(args)


def _run(args) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from .config import AppConfig
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("BMS Arayüzü")
    app.setStyle("Fusion")
    icon = _icon_path()
    if icon and os.path.exists(icon):
        from PySide6.QtGui import QIcon
        app.setWindowIcon(QIcon(icon))
    # Öz-testte kullanıcının ayarlarına dokunma
    cfg = AppConfig() if args.selftest else AppConfig.load()
    if args.sim:
        cfg.conn.transport = "simulator"
    win = MainWindow(cfg, autoconnect=args.sim)
    if args.selftest:
        return _selftest(app, win)
    if args.speed:
        i = win.cmb_speed.findData(args.speed)
        if i >= 0:
            win.cmb_speed.setCurrentIndex(i)
    win.show()
    if args.screenshot:
        def shot():
            win.grab().save(args.screenshot)
            app.quit()
        QTimer.singleShot(int(args.after * 1000), shot)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
