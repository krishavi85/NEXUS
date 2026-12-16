"""Generate NEXUS icon, installer wizard images and the PE version resource.
Deterministic: same inputs -> same files. Needs Pillow (build-time only)."""
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from nexus_version import __version__  # noqa: E402

BG, CYAN, VIOLET, DEEP = (6, 11, 20), (85, 226, 238), (190, 163, 255), (16, 27, 45)


def mark(size):
    """The NEXUS brand mark: hexagon + diamond on obsidian."""
    s = size * 4  # supersample
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.22), fill=BG + (255,))
    d.rounded_rectangle([s * .03, s * .03, s * .97, s * .97], radius=int(s * 0.2),
                        outline=(38, 56, 81, 255), width=max(1, int(s * .012)))
    cx = cy = s / 2
    hexagon = [(cx + s * .33 * math.cos(math.radians(a)),
                cy + s * .33 * math.sin(math.radians(a))) for a in range(30, 390, 60)]
    d.polygon(hexagon, fill=DEEP + (255,), outline=CYAN + (255,), width=max(2, int(s * .028)))
    r = s * .17
    d.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], fill=CYAN + (255,))
    d.ellipse([cx - s * .045, cy - s * .045, cx + s * .045, cy + s * .045], fill=BG + (255,))
    d.ellipse([s * .70, s * .22, s * .78, s * .30], fill=VIOLET + (255,))
    return img.resize((size, size), Image.LANCZOS)


def wizard(width, height, mark_px):
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    for y in range(height):  # subtle vertical glow
        t = y / height
        d.line([(0, y), (width, y)], fill=(int(6 + 10 * (1 - t)), int(11 + 24 * (1 - t)), int(20 + 40 * (1 - t))))
    m = mark(mark_px).convert("RGBA")
    img.paste(m, ((width - mark_px) // 2, int(height * (0.12 if height > 100 else 0.0))), m)
    return img


def main():
    sizes = [16, 24, 32, 48, 64, 128, 256]
    mark(256).save(HERE / "nexus.ico", sizes=[(s, s) for s in sizes])
    wizard(164, 314, 120).save(HERE / "wizard-large.bmp")
    wizard(55, 55, 55).save(HERE / "wizard-small.bmp")
    v = tuple(int(x) for x in __version__.split(".")) + (0,)
    (HERE / "version_info.txt").write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={v}, prodvers={v}, mask=0x3f, flags=0x0, OS=0x40004,
    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', "Singh's Innovation & Advisory"),
      StringStruct('LegalCopyright', "Copyright (c) 2026 Krishan Oedairadjsingh, Singh's Innovation & Advisory"),
      StringStruct('FileDescription', 'NEXUS AI Development Command Center'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('InternalName', 'NEXUS'),
      StringStruct('OriginalFilename', 'NEXUS.exe'),
      StringStruct('ProductName', 'NEXUS'),
      StringStruct('ProductVersion', '{__version__}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""", encoding="utf-8", newline="\n")
    print("assets written for", __version__)


if __name__ == "__main__":
    main()
