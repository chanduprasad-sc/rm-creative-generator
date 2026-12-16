"""Opt-in, zero-credit bgclear portrait cutouts for Streamlit."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps
import requests

from creative_core import CreativeError


class UnusableBgclearCutout(CreativeError):
    """bgclear responded, but did not return a usable transparent portrait."""


def remove_background(source: Path, cutout: Path, api_key: str) -> None:
    if not api_key:
        raise CreativeError("bgclear isn’t configured. Choose Standard or ask the app admin.")
    try:
        with Image.open(source) as image:
            if image.width * image.height > 32_000_000:
                raise ValueError
            portrait = ImageOps.exif_transpose(image).convert("RGB")
            portrait.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
        payload = BytesIO()
        portrait.save(payload, format="JPEG", quality=95)
    except (OSError, ValueError, Image.DecompressionBombError):
        raise CreativeError("bgclear needs a readable photo of at most 32 megapixels.") from None

    safe_errors = {
        401: "bgclear rejected its API key. Ask the app admin to check Streamlit Secrets.",
        429: "bgclear is rate-limited. Try again shortly or choose Standard.",
        503: "bgclear is busy. Try again shortly or choose Standard.",
        422: "bgclear couldn’t process this portrait. Try a clearer photo or choose Standard.",
    }
    try:
        with requests.post(
            "https://www.bgclear.ai/api/v1/remove",
            headers={"Authorization": f"Bearer {api_key}", "Accept": "image/png"},
            files={"image_file": ("portrait.jpg", payload.getvalue(), "image/jpeg")},
            data={"size": "preview", "format": "png", "store": "false"},
            timeout=(5, 35), stream=True, allow_redirects=False,
        ) as response:
            if response.status_code != 200:
                raise CreativeError(safe_errors.get(
                    response.status_code, f"bgclear couldn’t process this photo (HTTP {response.status_code}). Try Standard.",
                ))
            data = BytesIO()
            for chunk in response.iter_content(65536):
                data.write(chunk)
                if data.tell() > 4 * 1024 * 1024:
                    raise ValueError
        data.seek(0)
        with Image.open(data) as image:
            if image.format != "PNG" or max(image.size) > 800:
                raise ValueError
            rgba = image.convert("RGBA")
            alpha = rgba.getchannel("A")
            histogram = alpha.histogram()
            if (alpha.getextrema() == (255, 255)
                    or sum(histogram[128:]) < max(16, rgba.width * rgba.height * .002)):
                raise ValueError
            rgba.save(cutout, format="PNG")
    except requests.RequestException:
        raise CreativeError("Couldn’t reach bgclear. Try again or choose Standard.") from None
    except (OSError, ValueError, Image.DecompressionBombError):
        raise UnusableBgclearCutout("bgclear couldn’t return a usable cutout.") from None
