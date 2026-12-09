"""BMS Arayuzu.app paketini ve zip'ini üretir (Linux'ta da çalışır).

    python packaging/mac/build_app.py <çıktı klasörü>

Paket yapısı:
    BMS Arayuzu.app/Contents/Info.plist
    BMS Arayuzu.app/Contents/MacOS/BMSArayuzu      (bash başlatıcı)
    BMS Arayuzu.app/Contents/Resources/app/bms_ui  (kaynak kod)
    BMS Arayuzu.app/Contents/Resources/requirements.txt, icon.icns, icon.png
"""
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from bms_ui import __version__  # noqa: E402

APP = "BMS Arayuzu.app"
PLIST = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>BMS Arayüzü</string>
    <key>CFBundleDisplayName</key><string>BMS Arayüzü</string>
    <key>CFBundleIdentifier</key><string>local.bms.arayuzu</string>
    <key>CFBundleVersion</key><string>{__version__}</string>
    <key>CFBundleShortVersionString</key><string>{__version__}</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleExecutable</key><string>BMSArayuzu</string>
    <key>CFBundleIconFile</key><string>icon</string>
    <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
    <key>LSMinimumSystemVersion</key><string>11.0</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>LSApplicationCategoryType</key><string>public.app-category.developer-tools</string>
</dict>
</plist>
"""


def build(out: Path) -> Path:
    app = out / APP
    if app.exists():
        shutil.rmtree(app)
    c = app / "Contents"
    (c / "MacOS").mkdir(parents=True)
    res = c / "Resources"
    (res / "app").mkdir(parents=True)
    (c / "Info.plist").write_text(PLIST, encoding="utf-8")
    exe = c / "MacOS" / "BMSArayuzu"
    shutil.copy(HERE / "launcher.sh", exe)
    exe.chmod(0o755)
    shutil.copytree(ROOT / "bms_ui", res / "app" / "bms_ui",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy(ROOT / "requirements.txt", res / "requirements.txt")
    subprocess.run([sys.executable, str(HERE / "make_icon.py"), str(res)], check=True,
                   stdout=subprocess.DEVNULL)
    return app


def make_zip(app: Path, zip_path: Path) -> None:
    """Unix izinlerini (çalıştırılabilir bit) koruyan zip; Finder'da çift tıkla açılır."""
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(app.rglob("*")):
            arc = str(p.relative_to(app.parent))
            if p.is_dir():
                zi = zipfile.ZipInfo(arc + "/")
                zi.external_attr = (0o40755 << 16) | 0x10
                z.writestr(zi, b"")
            else:
                zi = zipfile.ZipInfo.from_file(p, arc)
                zi.compress_type = zipfile.ZIP_DEFLATED
                mode = 0o755 if os.access(p, os.X_OK) else 0o644
                zi.external_attr = (0o100000 | mode) << 16
                z.writestr(zi, p.read_bytes())


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "dist")
    out.mkdir(parents=True, exist_ok=True)
    app = build(out)
    zp = out / f"BMS_Arayuzu_Mac_v{__version__}.zip"
    make_zip(app, zp)
    print(app)
    print(zp)
