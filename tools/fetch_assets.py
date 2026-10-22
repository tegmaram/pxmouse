#!/usr/bin/env python3
"""Optional: fetch the manufacturer's product photo for your own mouse into assets/local/ (gitignored).

pxmouse ships a neutral silhouette instead of Logitech's artwork. If you want the real photo in your own
copy, this downloads Logitech's public product render and prepares the two sizes the UI uses. It stays on
your machine: assets/local/ is never committed. Needs Pillow (python3 -m pip install pillow).

    python3 tools/fetch_assets.py            # PRO X SUPERLIGHT (black), top view
    python3 tools/fetch_assets.py --mark     # also opt in to drawing the Logitech G mark in the sidebar
    python3 tools/fetch_assets.py --url URL  # any other top-view PNG with a transparent background
"""
import argparse
import io
import sys
import urllib.request
from pathlib import Path

DEFAULT_URL = ("https://resource.logitechg.com/content/dam/gaming/en/products/pro-x-superlight/"
               "pro-x-superlight-black-gallery-6.png")
DEST = Path(__file__).resolve().parent.parent / "assets" / "local"
HEIGHTS = (364, 728)          # the UI draws the photo 364 px tall (1x) / 728 px (2x)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--mark", action="store_true", help="opt in to the manufacturer's logo in the sidebar")
    args = ap.parse_args()
    try:
        from PIL import Image
    except ImportError:
        sys.exit("Pillow is required: python3 -m pip install pillow")
    req = urllib.request.Request(args.url, headers={"User-Agent": "pxmouse-fetch-assets"})
    with urllib.request.urlopen(req, timeout=30) as r:
        im = Image.open(io.BytesIO(r.read())).convert("RGBA")
    bbox = im.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    if not bbox:
        sys.exit("The image has no transparent background to crop; use a cut-out PNG.")
    im = im.crop(bbox)
    DEST.mkdir(parents=True, exist_ok=True)
    for h in HEIGHTS:
        w = round(im.width * h / im.height)
        im.resize((w, h), Image.LANCZOS).save(DEST / f"mouse-{h}.png")
    (DEST / "SOURCE.txt").write_text(f"{args.url}\nFor personal use only; do not redistribute.\n")
    if args.mark:
        (DEST / "use-logitech-mark").touch()
    print(f"Saved {', '.join(f'mouse-{h}.png' for h in HEIGHTS)} to {DEST}")


if __name__ == "__main__":
    main()
