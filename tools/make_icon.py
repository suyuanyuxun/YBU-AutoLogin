#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成桌面图标（构建期工具，仅维护图标时运行，运行时不需要 Pillow）。

    python tools/make_icon.py
"""
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets"
S = 1024
NAVY = "#14213D"
CREAM = "#F7F2E8"
LIME = "#D9F36B"


def arc_with_caps(draw, box, start, end, fill, width):
    draw.arc(box, start=start, end=end, fill=fill, width=width)
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    r = (box[2] - box[0]) / 2 - width / 2
    import math
    for angle in (start, end):
        x = cx + r * math.cos(math.radians(angle))
        y = cy + r * math.sin(math.radians(angle))
        rad = width / 2
        draw.ellipse((x - rad, y - rad, x + rad, y + rad), fill=fill)


def main():
    OUT.mkdir(exist_ok=True)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((24, 24, S - 24, S - 24), radius=248, fill=NAVY)
    # Wi-Fi 弧：以底部圆点上方为圆心，半透明高光增加一点原生图标的层次。
    cx, cy = S // 2, 670
    outer = (cx - 372, cy - 372, cx + 372, cy + 372)
    inner = (cx - 238, cy - 238, cx + 238, cy + 238)
    arc_with_caps(d, outer, 214, 326, CREAM, 86)
    arc_with_caps(d, inner, 214, 326, CREAM, 86)
    d.ellipse((cx - 82, cy - 82, cx + 82, cy + 82), fill=LIME)
    # 小尺寸下给亮色圆点加一点厚度，避免糊成一团。
    d.ellipse((cx - 34, cy - 34, cx + 34, cy + 34), fill="#F4FFC0")
    hi = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hi)
    hd.rounded_rectangle((24, 24, S - 24, 500), radius=248, fill=(255, 255, 255, 16))
    img = Image.alpha_composite(img, hi)

    icon = img.resize((256, 256), Image.Resampling.LANCZOS)
    icon.save(OUT / "ybu.ico", format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
    icon.save(OUT / "icon.png", format="PNG", optimize=True)
    print("wrote", OUT / "ybu.ico", (OUT / "ybu.ico").stat().st_size, "bytes")
    print("wrote", OUT / "icon.png", (OUT / "icon.png").stat().st_size, "bytes")


if __name__ == "__main__":
    main()
