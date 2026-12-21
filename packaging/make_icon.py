"""Draw icon.ico (a steering wheel, in Phone Deck's colors). Needs Pillow:
    python -m pip install pillow
    python packaging/make_icon.py
"""
import math
import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BG, EDGE, ACCENT, HUB = "#151a21", "#232b35", "#3d8bfd", "#f0f3f5"


def draw(size):
    s = size * 4  # draw big, then shrink for smooth edges
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, s - 1, s - 1], radius=s * 0.22, fill=BG, outline=EDGE, width=max(1, s // 64))
    c, r, w = s / 2, s * 0.33, s * 0.085
    d.ellipse([c - r, c - r, c + r, c + r], outline=ACCENT, width=int(w))
    for ang in (90, 210, 330):  # three spokes, the bottom one pointing down
        a = math.radians(ang)
        d.line([c, c, c + (r - w / 2) * math.cos(a), c + (r - w / 2) * math.sin(a)], fill=ACCENT, width=int(w * 0.8))
    h = s * 0.09
    d.ellipse([c - h, c - h, c + h, c + h], fill=HUB)
    # marker at 12 o'clock, like a real wheel's top stripe
    d.rounded_rectangle([c - w * 0.45, c - r - w * 0.6, c + w * 0.45, c - r + w * 0.6], radius=w * 0.2, fill="#f5a524")
    return im.resize((size, size), Image.LANCZOS)


def main():
    sizes = [16, 24, 32, 48, 64, 128, 256]
    big = draw(256)
    big.save(os.path.join(ROOT, "icon.ico"), sizes=[(n, n) for n in sizes])
    big.save(os.path.join(ROOT, "docs", "icon.png"))
    print("wrote icon.ico and docs/icon.png")


if __name__ == "__main__":
    main()
