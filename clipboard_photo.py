"""Decode and validate a clipboard photo before it enters the rendering pipeline."""
import base64
import binascii
from io import BytesIO

from PIL import Image

from creative_core import MAX_UPLOAD_BYTES

SUFFIXES = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


def decode_clipboard_photo(encoded: str) -> tuple[bytes, str]:
    if not isinstance(encoded, str) or not encoded:
        raise ValueError("No photo was received. Try pasting again.")
    if len(encoded) > 4 * ((MAX_UPLOAD_BYTES + 2) // 3):
        raise ValueError("The photo must be 12 MB or smaller.")
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > MAX_UPLOAD_BYTES:
            raise ValueError("The photo must be 12 MB or smaller.")
        with Image.open(BytesIO(raw)) as image:
            suffix = SUFFIXES.get(image.format)
            if not suffix or image.width * image.height > 25_000_000 or getattr(image, "is_animated", False):
                raise ValueError("Use a still JPG, PNG, or WEBP photo of 25 megapixels or less.")
            image.verify()
        return raw, suffix
    except (binascii.Error, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("Couldn’t read that photo. Try pasting again or upload the file.") from exc
