"""PyInstaller giriş noktası (bms_ui/__main__.py göreli içe aktarma kullandığı için)."""
import sys

from bms_ui.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
