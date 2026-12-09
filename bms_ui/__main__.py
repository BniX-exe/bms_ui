"""Çalıştırma:  python -m bms_ui  [--sim] [--speed 10]"""
from __future__ import annotations

import argparse
import sys


def main() -> int:
    ap = argparse.ArgumentParser(description="BMS izleme arayüzü")
    ap.add_argument("--sim", action="store_true", help="Simülatörle hemen bağlan")
    ap.add_argument("--speed", type=int, default=None, help="Simülatör hız çarpanı (1,5,10,30,60,120)")
    ap.add_argument("--screenshot", metavar="PNG", help="(geliştirici) N saniye sonra ekran görüntüsü al ve çık")
    ap.add_argument("--after", type=float, default=20.0, help="--screenshot için bekleme süresi [s]")
    args = ap.parse_args()

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from .config import AppConfig
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("BMS Arayüzü")
    app.setStyle("Fusion")
    import os
    icon = os.environ.get("BMS_ICON")   # Mac uygulama paketi Dock simgesi için verir
    if icon and os.path.exists(icon):
        from PySide6.QtGui import QIcon
        app.setWindowIcon(QIcon(icon))
    cfg = AppConfig.load()
    if args.sim:
        cfg.conn.transport = "simulator"
    win = MainWindow(cfg, autoconnect=args.sim)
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
