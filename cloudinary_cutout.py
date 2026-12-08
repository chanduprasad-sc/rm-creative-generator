"""Opt-in, authenticated portrait cutouts for Streamlit."""

from io import BytesIO
import logging
from pathlib import Path
import re
from urllib.parse import urlsplit
from uuid import uuid4

from PIL import Image, ImageOps
import requests

from creative_core import CreativeError


def remove_background(source: Path, cutout: Path, credentials: tuple[str, str, str]) -> None:
    cloud, key, secret = credentials
    if not all(credentials) or not re.fullmatch(r"[\w-]+", cloud, flags=re.ASCII):
        raise CreativeError("Cloudinary isn’t configured. Choose Standard background removal or ask the app admin.")
    base = f"https://api.cloudinary.com/v1_1/{cloud}/image"
    public_id = f"rm-cutout-{uuid4().hex}"

    asset = {"type": "authenticated", "public_id": public_id}

    # Normalize orientation, limit pixel size, and strip EXIF before sending.
    try:
        with Image.open(source) as image:
            if image.width * image.height > 32_000_000:
                raise ValueError
            portrait = ImageOps.exif_transpose(image).convert("RGB")
            portrait.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
        payload = BytesIO()
        portrait.save(payload, format="JPEG", quality=95)
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise CreativeError("Cloudinary needs a readable photo of at most 32 megapixels.") from exc

    cleanup_needed = True
    try:
        with requests.post(f"{base}/upload", auth=(key, secret),
                           data={**asset, "eager": "e_background_removal/png", "overwrite": "false", "backup": "false"},
                           files={"file": ("portrait.jpg", payload.getvalue(), "image/jpeg")},
                           timeout=(5, 55), allow_redirects=False) as upload:
            if upload.status_code == 401:
                cleanup_needed = False
                raise CreativeError(
                    "Cloudinary rejected the API credentials (HTTP 401). Check that the cloud name "
                    "and enabled API key/secret pair are from the same product environment in Streamlit Secrets. "
                    "Standard background removal is still available."
                )
            if upload.status_code != 200:
                raise CreativeError(f"Cloudinary couldn’t process this photo (HTTP {upload.status_code}). Try Standard background removal.")
            url = upload.json()["eager"][0]["secure_url"]
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.netloc != "res.cloudinary.com"
                or not parsed.path.startswith(f"/{cloud}/image/authenticated/")):
            raise ValueError
        with requests.get(url, timeout=(5, 20), stream=True, allow_redirects=False) as response:
            if response.status_code != 200:
                raise ValueError
            data = BytesIO()
            for chunk in response.iter_content(65536):
                data.write(chunk)
                if data.tell() > 16 * 1024 * 1024:
                    raise ValueError
        data.seek(0)
        with Image.open(data) as image:
            if image.format != "PNG" or image.width * image.height > 1800 ** 2:
                raise ValueError
            rgba = image.convert("RGBA")
            alpha = rgba.getchannel("A")
            if alpha.getextrema() == (255, 255) or not alpha.getbbox():
                raise ValueError
            rgba.save(cutout, format="PNG")
    except (requests.RequestException, OSError, ValueError, KeyError, IndexError, TypeError, Image.DecompressionBombError) as exc:
        raise CreativeError("Cloudinary couldn’t return a usable cutout. Try again or choose Standard background removal.") from exc
    finally:
        # Also try after timeouts: the service might have accepted the upload.
        if cleanup_needed:
            try:
                with requests.post(f"{base}/destroy", auth=(key, secret), data={**asset, "invalidate": "true"},
                                   timeout=(4, 8), allow_redirects=False) as response:
                    if response.status_code != 200 or response.json().get("result") not in ("ok", "not found"):
                        raise ValueError
            except (requests.RequestException, ValueError, AttributeError):
                logging.getLogger(__name__).warning("Cloudinary cleanup not confirmed for asset %s", public_id)
