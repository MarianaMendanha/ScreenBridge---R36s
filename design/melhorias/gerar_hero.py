"""Hero pictures of Sistema > Melhorias for the console menu (needs Pillow; run on a PC).

For each pair of 3DS Pokémon it writes, into server/screenbridge/data/melhorias/:
  <pair>-fundo.png   the blurred, darkened scene behind the covers (with the covers' shadows)
  <pair>-capas.png   the same with the two covers on it
  banner-<name>.png  the wide pictures (Stardew, Dragon's Crown, Stadium), cut to the strip
The menu draws the link circle itself and greys out a cover the person doesn't have, using
both files (so the console never needs Pillow). Only the original covers in capas/ are used.

    python design/melhorias/gerar_hero.py
"""

from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter

HERE = Path(__file__).resolve().parent
OUT = HERE.parents[1] / "server" / "screenbridge" / "data" / "melhorias"
PAIRS = (("x", "y"), ("sun", "moon"), ("ultra-sun", "ultra-moon"), ("omega-ruby", "alpha-sapphire"))
W, H = 534, 178          # the card's picture strip (card 536 wide, 1 px border)
CH = 152                 # cover height; 880x600 art -> 223 wide
GAP = 44


def cover(name: str) -> Image.Image:
    im = Image.open(HERE / "capas" / f"pokemon-{name}.png").convert("RGBA")
    cw = round(im.width * CH / im.height)
    return im.resize((cw, CH), Image.LANCZOS)


def backdrop(name: str) -> Image.Image:
    im = Image.open(HERE / "capas" / f"pokemon-{name}.png").convert("RGB")
    s = max(W / im.width, H / im.height) * 1.2
    im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    x, y = (im.width - W) // 2, (im.height - H) // 2
    im = im.crop((x, y, x + W, y + H)).filter(ImageFilter.GaussianBlur(14))
    return ImageEnhance.Brightness(im).enhance(0.55)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for left, right in PAIRS:
        a, b = cover(left), cover(right)
        x0 = (W - (a.width + GAP + b.width)) // 2
        y0 = (H - CH) // 2
        spots = ((a, x0), (b, x0 + a.width + GAP))
        bg = backdrop(left).convert("RGBA")
        shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        for im, x in spots:
            mask = im.split()[3].point(lambda v: int(v * 0.55))
            shadow.paste((0, 0, 0, 255), (x, y0 + 6), mask)
        bg = Image.alpha_composite(bg, shadow.filter(ImageFilter.GaussianBlur(8)))
        bg.convert("RGB").save(OUT / f"{left}-{right}-fundo.png", optimize=True)
        full = bg.copy()
        for im, x in spots:
            full.alpha_composite(im, (x, y0))
        full.convert("RGB").save(OUT / f"{left}-{right}-capas.png", optimize=True)
        print(left, right, "x", spots[0][1], spots[1][1], "w", a.width, b.width)
    for f in sorted((HERE / "capas").glob("banner-*.png")):   # one wide picture instead of two covers
        if f.stem.endswith("-gc"):      # GameCube Animal Crossing: for later, not in the menu yet
            continue
        im = Image.open(f).convert("RGB")
        s = max(W / im.width, H / im.height)
        im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
        x, y = (im.width - W) // 2, (im.height - H) // 2
        im.crop((x, y, x + W, y + H)).save(OUT / f.name, optimize=True)
        print(f.name)


if __name__ == "__main__":
    main()
