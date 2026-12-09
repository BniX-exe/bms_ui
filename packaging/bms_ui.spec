# PyInstaller tanımı. Doğrudan değil, packaging/build.py üzerinden çalıştırın:
#     python packaging/build.py
# macOS: dist/BMS Arayuzu.app      Windows: dist/BMS_Arayuzu.exe (tek dosya)
import os
import sys

from PyInstaller.utils.hooks import collect_submodules, copy_metadata

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
ICONS = os.environ.get("BMS_ICON_DIR", os.path.join(ROOT, "build", "icons"))
sys.path.insert(0, ROOT)
from bms_ui import __version__  # noqa: E402

NAME = "BMS Arayuzu"
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

hiddenimports = (
    collect_submodules("serial.urlhandler")       # serial_for_url("socket://...")
    + collect_submodules("serial.tools")
    + collect_submodules("can.interfaces")        # python-can arayüzleri dinamik yüklenir
    + collect_submodules("pyqtgraph.graphicsItems")
)
datas = [(os.path.join(ICONS, "icon.png"), ".")]
datas += copy_metadata("python-can")              # can arayüz giriş noktaları

# Kullanılmayan büyük Qt/Python modülleri (paket boyutunu küçültür)
excludes = [
    "tkinter", "matplotlib", "scipy", "pandas", "IPython", "pytest",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtPdf",
    "PySide6.QtNetwork", "PySide6.QtMultimedia", "PySide6.Qt3DCore", "PySide6.QtWebEngineCore",
    "PySide6.QtSql", "PySide6.QtTest",
    "PySide6.QtDBus", "PySide6.QtConcurrent", "PySide6.QtDesigner", "PySide6.QtHelp",
    "PyQt5", "PyQt6",
]

a = Analysis(
    [os.path.join(SPECPATH, "entry.py")],
    pathex=[ROOT],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

if IS_WIN:
    # Tek dosya: çift tıkla açılır, kurulum gerekmez
    exe = EXE(
        pyz, a.scripts, a.binaries, a.datas, [],
        name="BMS_Arayuzu",
        console=False,
        icon=os.path.join(ICONS, "icon.ico"),
        upx=False,
    )
else:
    exe = EXE(
        pyz, a.scripts, [],
        exclude_binaries=True,
        name="BMSArayuzu",
        console=False,
        upx=False,
        argv_emulation=False,
        target_arch=None,
    )
    coll = COLLECT(exe, a.binaries, a.datas, name=NAME, upx=False)
    if IS_MAC:
        app = BUNDLE(
            coll,
            name=f"{NAME}.app",
            icon=os.path.join(ICONS, "icon.icns"),
            bundle_identifier="tr.edu.bms.arayuzu",
            version=__version__,
            info_plist={
                "CFBundleName": "BMS Arayüzü",
                "CFBundleDisplayName": "BMS Arayüzü",
                "CFBundleShortVersionString": __version__,
                "CFBundleVersion": __version__,
                "LSMinimumSystemVersion": "12.0",
                "NSHighResolutionCapable": True,
                "LSApplicationCategoryType": "public.app-category.developer-tools",
            },
        )
