"""PyInstaller ile Python gömülü uygulama paketi üretir.

    python packaging/build.py            # derle + paketle + öz-test
    python packaging/build.py --no-test  # öz-testi atla

Çıktı (dist/):
    macOS:   BMS Arayuzu.app  ve  BMS_Arayuzu_Mac_v<sürüm>.zip
    Windows: BMS_Arayuzu.exe  ve  BMS_Arayuzu_Windows_v<sürüm>.exe
Windows paketi yalnızca Windows'ta, macOS paketi yalnızca macOS'ta derlenebilir
(GitHub Actions: .github/workflows/build.yml).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from bms_ui import __version__  # noqa: E402

DIST = ROOT / "dist"
BUILD = ROOT / "build"
ICONS = BUILD / "icons"


def run(cmd, **kw) -> None:
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def build() -> Path:
    run([sys.executable, HERE / "make_icon.py", ICONS], stdout=subprocess.DEVNULL)
    env = dict(os.environ, BMS_ICON_DIR=str(ICONS))
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--distpath", DIST, "--workpath", BUILD / "pyinstaller", HERE / "bms_ui.spec"],
        cwd=ROOT, env=env)
    if sys.platform == "darwin":
        app = DIST / "BMS Arayuzu.app"
        # PyInstaller ad-hoc imzalar; paket bütünlüğünü doğrula
        run(["codesign", "--verify", "--deep", "--strict", app])
        return app
    if sys.platform == "win32":
        return DIST / "BMS_Arayuzu.exe"
    return DIST / "BMS Arayuzu" / "BMSArayuzu"


def executable(target: Path) -> Path:
    if target.suffix == ".app":
        return target / "Contents" / "MacOS" / "BMSArayuzu"
    return target


def selftest(target: Path) -> None:
    """Paketlenmiş uygulamayı ekransız açar; tüm modüller yüklenip pencere
    kurulabiliyorsa 0 ile çıkar."""
    report = BUILD / "selftest.txt"
    report.unlink(missing_ok=True)
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", BMS_SELFTEST_OUT=str(report))
    r = subprocess.run([str(executable(target)), "--selftest"], env=env,
                       capture_output=True, text=True, timeout=300)
    out = report.read_text(encoding="utf-8") if report.exists() else ""
    out += (r.stdout or "") + (r.stderr or "")
    print(out.strip())
    if r.returncode != 0 or "SELFTEST OK" not in out:
        raise SystemExit(f"Öz-test başarısız (çıkış kodu {r.returncode})")


def package(target: Path) -> Path:
    if sys.platform == "darwin":
        out = DIST / f"BMS_Arayuzu_Mac_v{__version__}.zip"
        out.unlink(missing_ok=True)
        # ditto: sembolik bağları ve imzayı koruyan, Finder'ın açabildiği zip
        run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", target, out])
        return out
    if sys.platform == "win32":
        out = DIST / f"BMS_Arayuzu_Windows_v{__version__}.exe"
        shutil.copy2(target, out)
        return out
    out = DIST / f"BMS_Arayuzu_Linux_v{__version__}"
    shutil.make_archive(str(out), "gztar", target.parent.parent, target.parent.name)
    return Path(str(out) + ".tar.gz")


if __name__ == "__main__":
    target = build()
    if "--no-test" not in sys.argv:
        selftest(target)
    art = package(target)
    print(f"\nPaket: {art}  ({art.stat().st_size / 1e6:.1f} MB)")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"artifact={art}\n")
