"""Inspect raster metadata before allocating native pixel buffers."""
from io import BytesIO

from PIL import Image


def validate_raster(data: bytes, media_type: str) -> None:
    expected = {"image/png": "PNG", "image/jpeg": "JPEG"}[media_type]
    try:
        with Image.open(BytesIO(data), formats=[expected]) as image:
            if image.width * image.height > 20_000_000 or max(image.size) > 10000:
                raise ValueError("Image exceeds 20 megapixels or 10000 pixels per side")
            if getattr(image, "is_animated", False):
                raise ValueError("Use a single, still image")
            image.verify()
    except (Image.DecompressionBombError, OSError, SyntaxError, OverflowError):
        raise ValueError("Invalid or oversized image") from None
