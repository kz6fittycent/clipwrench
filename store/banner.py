"""Snap Store banner (2160x720, 3:1): the icon, what it is, and the real screen in a window.

Regenerate in devbox (needs Pillow, rsvg-convert and the Ubuntu fonts):
    python3 store/banner.py
"""

import io
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).parent
W, H = 2160, 720
FONTS = "/usr/share/fonts/truetype/ubuntu/"


def font(name: str, size: int, weight: str) -> ImageFont.FreeTypeFont:
    made = ImageFont.truetype(FONTS + name, size)
    made.set_variation_by_name(weight)
    return made


def sans(size: int, weight: str) -> ImageFont.FreeTypeFont:
    return font("UbuntuSans[wdth,wght].ttf", size, weight)


im = Image.new("RGB", (W, H))
d = ImageDraw.Draw(im)
top, bottom = (13, 34, 48), (29, 74, 92)  # as in the icon
for y in range(H):
    share = y / (H - 1)
    mixed = [round(a + (b - a) * share) for a, b in zip(top, bottom, strict=True)]
    d.line([(0, y), (W, y)], fill=tuple(mixed))

svg = ["rsvg-convert", "-w", "170", str(HERE / "icon.svg")]
png = subprocess.run(svg, capture_output=True, check=True).stdout
icon = Image.open(io.BytesIO(png)).convert("RGBA")
im.paste(icon, (130, 108), icon)

d.text((328, 236), "ClipWrench", font=sans(122, "Bold"), fill=(255, 178, 36), anchor="ls")
d.text((136, 378), "Your AI edits your videos.", font=sans(58, "Medium"), fill=(240, 246, 249),
       anchor="ls")  # fmt: skip
d.text((136, 456), "Whole sentences. Checked cuts. Shorts too.", font=sans(42, "Regular"),
       fill=(184, 208, 219), anchor="ls")  # fmt: skip
d.text((138, 572), "snap install clipwrench", font=font("UbuntuMono[wght].ttf", 44, "Regular"),
       fill=(126, 224, 168), anchor="ls")  # fmt: skip

x0, y0, x1, y1 = 1130, 60, 2070, 660
d.rounded_rectangle([x0 + 10, y0 + 14, x1 + 10, y1 + 14], 22, fill=(7, 19, 27))
d.rounded_rectangle([x0, y0, x1, y1], 22, fill=(15, 23, 32), outline=(70, 110, 128), width=2)
d.rounded_rectangle([x0, y0, x1, y0 + 52], 22, fill=(38, 62, 75))
d.rectangle([x0 + 2, y0 + 30, x1 - 2, y0 + 52], fill=(38, 62, 75))
for i, color in enumerate([(237, 106, 94), (245, 191, 79), (98, 197, 84)]):
    d.ellipse([x0 + 24 + i * 34, y0 + 16, x0 + 44 + i * 34, y0 + 36], fill=color)
d.text(((x0 + x1) / 2, y0 + 26), "clipwrench", font=sans(26, "Medium"), fill=(214, 228, 235),
       anchor="mm")  # fmt: skip

wide, tall = x1 - x0 - 4, y1 - y0 - 54
shot = Image.open(HERE / "screenshots/1-work.png").convert("RGB")
shot = shot.crop((14, 14, 1114, 14 + round(1100 * tall / wide))).resize((wide, tall), Image.LANCZOS)
mask = Image.new("L", shot.size, 0)
ImageDraw.Draw(mask).rounded_rectangle([0, -40, wide - 1, tall - 1], 20, fill=255)
im.paste(shot, (x0 + 2, y0 + 52), mask)
im.save(HERE / "banner.png", optimize=True)
