"""Export the dashboard sunrise to packaged PNGs and the HA sidebar path."""
import math
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

root = Path("custom_components/solar_sentinel")
assets = root / "brand"
docs = Path("docs/branding")
script = root / "www/solar-sentinel.js"
source = script.read_text()
svg = re.search(r'<div class="logo">(<svg.*?</svg>)', source)[1]
rays, sun = ET.fromstring(svg)
square = svg.replace('viewBox="0 0 42 38"', 'xmlns="http://www.w3.org/2000/svg" viewBox="-2 -4.5 46 46"')
(docs / "icon.svg").write_text(square + "\n")


def export(src, dest, height):
    subprocess.run(["inkscape", str(src), "-h", str(height), "-o", str(dest.resolve())], check=True)


for suffix, scale in [("", 1), ("@2x", 2)]:
    export(docs / "icon.svg", assets / f"icon{suffix}.png", 256 * scale)
(root / "icon.png").write_bytes((assets / "icon.png").read_bytes())
for mode in ("", "dark_"):
    for suffix, scale in [("", 1), ("@2x", 2)]:
        export(docs / f"{mode}logo.svg", assets / f"{mode}logo{suffix}.png", 128 * scale)

# Home Assistant's icon API expects a filled, monochrome path in 24 units.
# Expand each round-ended stroke into a capsule with the same winding as the sun.
def point(x, y):
    return f"{(x + 2) * 12 / 23:.4f} {(y + 4.5) * 12 / 23:.4f}"


def arc(radius):
    r = radius * 12 / 23
    return f"A{r:.4f} {r:.4f} 0 0 1 "


assert sun.get("d") == "M8 20a13 13 0 0 1 26 0Z"
path = "M" + point(8, 20) + arc(13) + point(34, 20) + "Z"
radius = float(rays.get("stroke-width")) / 2
for segment in rays.get("d").split("M")[1:]:
    x, y, cmd, values = re.fullmatch(r"(\d+) (\d+)([HVL])([0-9 ]+)", segment).groups()
    x, y = int(x), int(y)
    u = x if cmd == "V" else int(values.split()[0])
    v = y if cmd == "H" else int(values.split()[-1])
    scale = radius / math.hypot(u - x, v - y)
    dx, dy = (v - y) * scale, (x - u) * scale
    path += ("M" + point(x + dx, y + dy) + "L" + point(u + dx, v + dy)
             + arc(radius) + point(u - dx, v - dy) + "L" + point(x - dx, y - dy)
             + arc(radius) + point(x + dx, y + dy) + "Z")
source, changes = re.subn(r'const sunrisePath = "[^"]*";', f'const sunrisePath = "{path}";', source)
assert changes == 1
script.write_text(source)
