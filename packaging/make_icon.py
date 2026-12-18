"""Draw a simple app icon (three phones) and save icon.ico. Usage: python make_icon.py out.ico"""
import sys
from PIL import Image, ImageDraw

def draw(size):
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    s = size / 64.0
    d.rounded_rectangle([2 * s, 2 * s, 62 * s, 62 * s], radius=12 * s, fill=(38, 110, 200, 255))
    for i, x in enumerate((9, 25, 41)):
        y = 14 if i == 1 else 18
        d.rounded_rectangle([x * s, y * s, (x + 14) * s, (y + 30) * s], radius=3 * s,
                            fill=(255, 255, 255, 255))
        d.rectangle([(x + 2) * s, (y + 3) * s, (x + 12) * s, (y + 24) * s], fill=(120, 200, 120, 255))
    return im

out = sys.argv[1] if len(sys.argv) > 1 else "icon.ico"
sizes = [16, 24, 32, 48, 64, 128, 256]
draw(256).save(out, sizes=[(n, n) for n in sizes])
print("wrote", out)
