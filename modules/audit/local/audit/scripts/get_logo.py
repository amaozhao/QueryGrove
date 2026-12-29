#!/usr/bin/env python3
"""Embed an optional, explicitly supplied local raster logo. Never contact a host."""
import argparse
import base64
import io
import json
from pathlib import Path

MAX_BYTES = 2_000_000


def find(domain, image=None):
    """The legacy domain argument is a label only. Missing images stay missing."""
    result = {"domain": domain, "ok": False}
    if image is None:
        return result
    try:
        from PIL import Image
        with Path(image).open("rb") as f:
            raw = f.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return result
        with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP", "ICO", "GIF"]) as im:
            if min(im.size) < 16 or max(im.size) > 2048:
                return result
            im.thumbnail((256, 256))
            out = io.BytesIO()
            im.convert("RGBA").save(out, format="PNG")
            result.update(ok=True, width=im.width, height=im.height, source="local", type="image/png",
                          data="data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii"))
    except (ImportError, OSError, ValueError, KeyError):
        return result
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domain")
    parser.add_argument("--file", type=Path, help="local PNG, JPEG, WebP, GIF or ICO")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    data = json.dumps(find(args.domain, args.file), indent=2)
    if args.out:
        with args.out.open("x", encoding="utf-8") as out:
            out.write(data)
    else:
        print(data)


if __name__ == "__main__":
    main()
