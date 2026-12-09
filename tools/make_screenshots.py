"""README ekran görüntülerini simülatörle üretir (geliştirici aracı).

    QT_QPA_PLATFORM=offscreen python tools/make_screenshots.py screenshots/
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from bms_ui.config import AppConfig
from bms_ui.ui.main_window import MainWindow

out = sys.argv[1] if len(sys.argv) > 1 else "screenshots"
os.makedirs(out, exist_ok=True)
app = QApplication(sys.argv)
app.setStyle("Fusion")
cfg = AppConfig()           # her zaman varsayılan ayarlarla
cfg.save = lambda *a, **k: None
w = MainWindow(cfg)
w.show()
w._connect()

steps = []


def at(sec, fn):
    steps.append((sec, fn))


def shot(name):
    def f():
        w.grab().save(os.path.join(out, name))
        print("kaydedildi:", name)
    return f


def tab(i):
    return lambda: w.tabs.setCurrentIndex(i)


w.cmb_speed.setCurrentIndex(w.cmb_speed.findData(5))
at(17, tab(1))
at(18, shot("02_akim_paket.png"))
at(19, lambda: (w.cmb_profile.setCurrentIndex(w.cmb_profile.findData("cycle")),
                w.cmb_speed.setCurrentIndex(w.cmb_speed.findData(120)), w.tabs.setCurrentIndex(4)))
at(52, shot("03_soh.png"))
at(52.5, tab(0))
at(80, shot("01_ana_ekran.png"))
at(80.5, lambda: (w.chk_f_heat.setChecked(True), w.chk_f_sensor.setChecked(True),
                  w.cmb_speed.setCurrentIndex(w.cmb_speed.findData(30))))
at(100, tab(5))
at(101, shot("04_ariza_olay_gunlugu.png"))
at(101.5, tab(2))
at(102.5, shot("05_sicaklik_ariza.png"))
at(103, app.quit)
for sec, fn in steps:
    QTimer.singleShot(int(sec * 1000), fn)
sys.exit(app.exec())
