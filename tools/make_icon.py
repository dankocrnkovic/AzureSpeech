"""Draw the integration icon: a white microphone on a blue rounded square."""

from pathlib import Path
import sys

from PIL import Image, ImageDraw

S = 2048  # supersampled canvas


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # Vertical gradient background in a rounded square.
    grad = Image.new("RGBA", (S, S))
    top, bottom = (33, 150, 243), (13, 71, 161)
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / (S - 1)
        gd.line([(0, y), (S, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.22), fill=255)
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)
    cx = S // 2
    # Capsule.
    cw, ch, ctop = int(S * 0.24), int(S * 0.40), int(S * 0.16)
    d.rounded_rectangle([cx - cw // 2, ctop, cx + cw // 2, ctop + ch], radius=cw // 2, fill=white)
    # Grille lines on the capsule.
    blue = (21, 101, 192, 255)
    lw = int(S * 0.018)
    for i in range(3):
        y = ctop + int(ch * (0.30 + i * 0.14))
        d.rounded_rectangle([cx - int(cw * 0.28), y - lw // 2, cx + int(cw * 0.28), y + lw // 2], radius=lw // 2, fill=blue)
    # U-shaped holder.
    stroke = int(S * 0.045)
    hw = int(S * 0.38)
    htop = ctop + int(ch * 0.35)
    hbottom = ctop + ch + int(S * 0.10)
    d.arc([cx - hw // 2, htop - (hbottom - htop), cx + hw // 2, hbottom], start=0, end=180, fill=white, width=stroke)
    # Stem and base.
    stem_top = hbottom - stroke // 2
    stem_bottom = int(S * 0.80)
    d.rounded_rectangle([cx - stroke // 2, stem_top, cx + stroke // 2, stem_bottom], radius=stroke // 2, fill=white)
    bw = int(S * 0.30)
    d.rounded_rectangle([cx - bw // 2, stem_bottom - stroke // 2, cx + bw // 2, stem_bottom + stroke // 2], radius=stroke // 2, fill=white)
    # Sound waves on both sides.
    for side in (-1, 1):
        for k, r in enumerate((0.33, 0.42)):
            rad = int(S * r)
            box = [cx - rad, ctop + ch // 2 - rad, cx + rad, ctop + ch // 2 + rad]
            start, end = (-35, 35) if side == 1 else (145, 215)
            alpha = 230 if k == 0 else 150
            d.arc(box, start=start, end=end, fill=(255, 255, 255, alpha), width=int(S * 0.03))
    return img


def main(out_dir: str) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    big = draw()
    for name, size in (("icon.png", 256), ("icon@2x.png", 512)):
        big.resize((size, size), Image.LANCZOS).save(out / name, optimize=True)
        print(out / name, size)


if __name__ == "__main__":
    main(sys.argv[1])
