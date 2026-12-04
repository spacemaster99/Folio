"""Generate Folio's app icon (folio/resources/folio.png and folio.ico).

Run: python packaging/make_icon.py   (requires Pillow)
"""

from pathlib import Path

from PIL import Image, ImageDraw

S = 1024  # draw large, then downsample for crisp small sizes
OUT = Path(__file__).resolve().parent.parent / "folio" / "resources"


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # background tile
    d.rounded_rectangle((40, 40, S - 40, S - 40), radius=200, fill=(32, 86, 168))
    # page with a folded corner
    x0, y0, x1, y1, fold = 250, 170, 774, 854, 150
    d.polygon([(x0, y0), (x1 - fold, y0), (x1, y0 + fold), (x1, y1), (x0, y1)],
              fill=(255, 255, 255))
    d.polygon([(x1 - fold, y0), (x1 - fold, y0 + fold), (x1, y0 + fold)],
              fill=(196, 212, 236))
    # text lines
    for i, width in enumerate((380, 420, 300, 410, 360)):
        y = 380 + i * 82
        d.rounded_rectangle((x0 + 60, y, x0 + 60 + width, y + 30), radius=15,
                            fill=(150, 162, 180))
    # highlight across the second line
    d.rounded_rectangle((x0 + 40, 446, x0 + 500, 510), radius=14,
                        fill=(255, 196, 0, 150))
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    big = draw()
    big.resize((256, 256), Image.LANCZOS).save(OUT / "folio.png")
    big.save(OUT / "folio.ico",
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"wrote {OUT / 'folio.png'} and {OUT / 'folio.ico'}")


if __name__ == "__main__":
    main()
