# /// script
# requires-python = ">=3.12"
# dependencies = ["pillow>=10"]
# ///
"""Make a standby picture for the board: a plain black screen with a logo in
white in the top-left corner.

    uv run tools/standby_picture.py logo.png standby.jpg

``logo.png`` is the logo drawn dark on a light background. How dark each
point is becomes how solid the white logo is there. See docs/board-setup.md
for putting the picture on the board.
"""

import sys
from pathlib import Path

from PIL import Image, ImageOps

# The screen of the board this was made for (a 3.5 inch, 480x320).
SCREEN = (480, 320)
MARGIN = 14  # px from the top and left edges
LOGO_HEIGHT = 56  # px


def standby_picture(drawn: Image.Image) -> Image.Image:
    solid = ImageOps.invert(drawn.convert("L"))
    box = solid.getbbox()
    if box is None:
        raise ValueError("the logo picture is blank")
    solid = solid.crop(box)
    width = round(solid.width * LOGO_HEIGHT / solid.height)
    solid = solid.resize((width, LOGO_HEIGHT), Image.Resampling.LANCZOS)
    picture = Image.new("RGB", SCREEN, "black")
    picture.paste(Image.new("RGB", solid.size, "white"), (MARGIN, MARGIN), solid)
    return picture


def main(arguments: list[str]) -> int:
    if len(arguments) != 2:
        print(__doc__)
        return 2
    drawn, out = Path(arguments[0]), Path(arguments[1])
    # The board's own page takes a plain (not progressive) JPEG.
    standby_picture(Image.open(drawn)).save(out, "JPEG", quality=88, progressive=False)
    print(f"{out}: {SCREEN[0]}x{SCREEN[1]}, {out.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
