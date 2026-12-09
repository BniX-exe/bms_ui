"""Uygulama simgesi (icon.png 1024 px, icon.icns, icon.ico) üretir. Pillow gerekir.

    python packaging/make_icon.py <çıktı klasörü>
"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw

out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
S = 1024
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((60, 60, S - 60, S - 60), radius=200, fill=(24, 30, 42, 255))
# pil gövdesi
bx0, by0, bx1, by1 = 250, 250, 700, 800
d.rounded_rectangle((bx0, by0, bx1, by1), radius=50, outline=(220, 226, 235, 255), width=36)
d.rounded_rectangle((400, 190, 550, 250), radius=18, fill=(220, 226, 235, 255))
# 4 hücre çubuğu (yeşil -> sarı)
cols = [(46, 204, 113), (46, 204, 113), (120, 210, 90), (241, 196, 15)]
h = (by1 - by0 - 72 - 5 * 22) / 4
for i, c in enumerate(cols):
    y1 = by1 - 36 - 22 - i * (h + 22)
    d.rounded_rectangle((bx0 + 58, y1 - h, bx1 - 58, y1), radius=14, fill=c + (255,))
# sağda nabız/grafik çizgisi
pts = [(730, 640), (770, 640), (800, 520), (840, 760), (870, 600), (900, 640)]
d.line(pts, fill=(52, 152, 219, 255), width=26, joint="curve")
out.mkdir(parents=True, exist_ok=True)
img.save(out / "icon.png")
img.save(out / "icon.icns", sizes=[(16, 16), (32, 32), (64, 64), (128, 128), (256, 256), (512, 512), (1024, 1024)])
img.save(out / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("ok", out)
