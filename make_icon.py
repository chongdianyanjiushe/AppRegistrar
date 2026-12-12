"""Generate the App Registrar icon and shortcut artwork."""

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "assets"
S = 1024
SCALE = 4


def rounded_mask(size, radius):
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius=radius, fill=255)
    return mask


def make_icon() -> Image.Image:
    w = h = S * SCALE
    # Vertical blue-violet gradient.
    grad = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(grad)
    top = (112, 92, 255)
    bottom = (70, 128, 255)
    for y in range(h):
        t = y / max(1, h - 1)
        color = tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
        draw.line([(0, y), (w, y)], fill=color)

    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    img.paste(grad, (0, 0), rounded_mask((w, h), 220 * SCALE))

    md = ImageDraw.Draw(img)
    # Window/app card.
    md.rounded_rectangle(
        [236 * SCALE, 286 * SCALE, 788 * SCALE, 748 * SCALE],
        radius=64 * SCALE,
        fill=(255, 255, 255, 255),
    )
    md.rounded_rectangle(
        [318 * SCALE, 368 * SCALE, 706 * SCALE, 666 * SCALE],
        radius=26 * SCALE,
        fill=(83, 104, 245, 255),
    )
    # Title dots.
    for x in (302, 342, 382):
        md.ellipse(
            [(x - 9) * SCALE, (327 - 9) * SCALE, (x + 9) * SCALE, (327 + 9) * SCALE],
            fill=(120, 134, 255, 255),
        )
    # Plus sign inside the window.
    md.rounded_rectangle(
        [488 * SCALE, 420 * SCALE, 536 * SCALE, 614 * SCALE],
        radius=24 * SCALE,
        fill=(255, 255, 255, 255),
    )
    md.rounded_rectangle(
        [420 * SCALE, 488 * SCALE, 604 * SCALE, 536 * SCALE],
        radius=24 * SCALE,
        fill=(255, 255, 255, 255),
    )

    return img.resize((S, S), Image.LANCZOS)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    icon = make_icon()
    icon.save(OUT / "appreg_256.png")
    icon.resize((64, 64), Image.LANCZOS).save(OUT / "appreg_64.png")
    icon.resize((128, 128), Image.LANCZOS).save(OUT / "appreg_128.png")
    icon.save(
        OUT / "appreg.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"assets written to {OUT}")


if __name__ == "__main__":
    main()
