#!/usr/bin/env python3
"""Render HDFC Year End Bonanza or SMC Rain of Rewards creatives."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import secrets
import sys
from decimal import Decimal
from pathlib import Path

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps
except ImportError as exc:
    raise SystemExit("Pillow is required. Install it with: python3 -m pip install Pillow") from exc


SKILL_DIR = Path(__file__).resolve().parent.parent
LAYOUTS_PATH = SKILL_DIR / "references" / "template-layouts.json"
ASSETS_DIR = SKILL_DIR / "assets"
os.environ.setdefault("NUMBA_CACHE_DIR", "/tmp/year-end-rembg-numba")
GRADIENT_PALETTES = {
    "royal-violet": ("#102A68", "#7B2CBF"),
    "teal-midnight": ("#0B6E75", "#081B3A"),
    "indigo-magenta": ("#2636A8", "#B11D76"),
    "emerald-blue": ("#087F5B", "#1948A8"),
    "sunset-plum": ("#F06A35", "#64206E"),
    "wine-violet": ("#7A1838", "#44238D"),
    "navy-gold": ("#071B3D", "#A56A12"),
    "cyan-indigo": ("#087EA4", "#302B8F"),
}
REGULAR_FONT_CANDIDATES = (
    ASSETS_DIR / "fonts" / "Lato-Regular.ttf",
    Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
    Path("/usr/share/fonts/opentype/urw-base35/NimbusSans-Regular.otf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
)
BOLD_FONT_CANDIDATES = (
    ASSETS_DIR / "fonts" / "Lato-Bold.ttf",
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    Path("/usr/share/fonts/opentype/urw-base35/NimbusSans-Bold.otf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
)
DISPLAY_FONT_CANDIDATES = (
    ASSETS_DIR / "fonts" / "LilitaOne-Regular.ttf",
    Path("/System/Library/Fonts/Supplemental/Impact.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Black.ttf"),
    Path("/usr/share/fonts/opentype/urw-base35/NimbusSansNarrow-Bold.otf"),
    *BOLD_FONT_CANDIDATES,
)
RUN_FONT_CANDIDATES = (
    ASSETS_DIR / "fonts" / "Lato-BlackItalic.ttf",
    Path("/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Black.ttf"),
    Path("/usr/share/fonts/opentype/urw-base35/NimbusSansNarrow-BoldOblique.otf"),
    *BOLD_FONT_CANDIDATES,
)
METRIC_FONT_CANDIDATES = (
    Path("/System/Library/Fonts/Supplemental/Arial Rounded Bold.ttf"),
    Path("/System/Library/Fonts/SFNSRounded.ttf"),
    Path("/System/Library/Fonts/SFCompactRounded.ttf"),
    *BOLD_FONT_CANDIDATES,
)
UNICODE_FONT_CANDIDATES = (
    ASSETS_DIR / "fonts" / "Lato-Bold.ttf",
    Path("/System/Library/Fonts/Supplemental/Devanagari Sangam MN.ttc"),
    Path("/System/Library/Fonts/Kohinoor.ttc"),
    Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    *BOLD_FONT_CANDIDATES,
)
FONT_FAMILIES = {
    "regular": REGULAR_FONT_CANDIDATES,
    "bold": BOLD_FONT_CANDIDATES,
    "display": DISPLAY_FONT_CANDIDATES,
    "run": RUN_FONT_CANDIDATES,
    "metric": METRIC_FONT_CANDIDATES,
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path, help="Optional RM portrait image")
    parser.add_argument("--rm-name", default="", help="Optional RM name")
    parser.add_argument("--broker", choices=["HDFC", "SMC"], default="HDFC")
    parser.add_argument("--total-runs", help="If supplied, selects the HDFC slab automatically")
    parser.add_argument("--slab", choices=("Slab 1", "Mid Slab", "Highest Slab"), help="HDFC template when Runs is omitted")
    parser.add_argument("--bm")
    parser.add_argument("--am")
    parser.add_argument("--zm")
    parser.add_argument("--ch")
    parser.add_argument("--zh")
    parser.add_argument("--sh")
    parser.add_argument("--rh")
    parser.add_argument("--branch")
    parser.add_argument("--total-fees", "--subscription", dest="total_fees")
    parser.add_argument("--reward-points")
    parser.add_argument("--ftd-runs")
    parser.add_argument("--ftd-subscription")
    parser.add_argument("--portrait-zoom", type=float, default=1.0)
    parser.add_argument("--portrait-x", type=float, default=0.0, help="Horizontal shift as a fraction of the photo frame")
    parser.add_argument("--portrait-y", type=float, default=0.0, help="Vertical shift as a fraction of the photo frame")
    parser.add_argument("--portrait-cache", type=Path, help="Session-local prepared cutout and face metadata for quick reframing")
    parser.add_argument("--pre-cut", action="store_true", help="Input already has a transparent background")
    # Accept the old flag during rolling deployments, but never select that design.
    parser.add_argument("--premium-outfit", choices=("suit", "blazer"), help=argparse.SUPPRESS)
    parser.add_argument("--portrait-preview", action="store_true", help="Output only the framed portrait")
    parser.add_argument(
        "--gradient",
        choices=sorted(GRADIENT_PALETTES),
        help="Optional gradient palette override; defaults to a random curated palette",
    )
    output_group = parser.add_mutually_exclusive_group(required=True)
    output_group.add_argument("--output", type=Path)
    output_group.add_argument("--output-dir", type=Path)
    return parser.parse_args()


def runs_as_int(raw: str) -> int:
    cleaned = raw.replace(",", "").strip()
    if not re.fullmatch(r"\d+", cleaned):
        raise ValueError("total runs must be a non-negative whole number")
    return int(cleaned)


def normalize_fee_value(raw: str) -> str:
    """Use the designer's compact uppercase lakh format for numeric fees."""
    value = raw.strip().upper()
    numeric = re.fullmatch(r"(₹|RS\.?|INR)?\s*([\d,]+(?:\.\d+)?)", value)
    if numeric:
        amount = Decimal(numeric[2].replace(",", ""))
        if amount >= 100_000:
            lakhs = format(amount / Decimal(100_000), 'f')
            if '.' in lakhs:
                lakhs = lakhs.rstrip('0').rstrip('.')
            return f"{'₹' if numeric[1] else ''}{lakhs} LAKH"
    return re.sub(r"(?<=\d)\s*(?:L|LAC|LACS|LAKHS)$", " LAKH", value)



def select_layout(layouts: dict, runs: int, broker: str = "HDFC") -> tuple[str, dict]:
    for slab, layout in layouts.items():
        if layout.get("broker", "HDFC") != broker or layout.get("premium_outfit"):
            continue
        upper = layout["max_runs"]
        if runs >= layout["min_runs"] and (upper is None or runs <= upper):
            return slab, layout
    raise ValueError(f"no supplied {broker} template covers {runs} runs")


def scale_layout(layout: dict, size: tuple[int, int]) -> dict:
    """Map reference design coordinates to the original full-resolution PNG."""
    factor = size[0] / layout["reference_size"][0]
    if abs(size[1] / layout["reference_size"][1] - factor) > 0.01:
        raise ValueError("Template aspect ratio does not match the configured layout")
    lengths = {"photo_radius", "font_size", "max_width", "line_height", "bottom", "extrusion", "stroke", "head_width"}
    vectors = {"xy", "start", "photo_box", "shadow", "collar", "badge_box"}

    def scaled(value, key=""):
        if key == "optional_metric_clear":
            return {k: [[round(v * factor) for v in box] for box in boxes] for k, boxes in value.items()}
        if isinstance(value, dict):
            return {k: scaled(v, k) for k, v in value.items()}
        if key in lengths and isinstance(value, (int, float)):
            return round(value * factor)
        if key in vectors:
            return [round(v * factor) for v in value]
        if key in ("clear_boxes", "rules"):
            return [[round(v * factor) for v in box] for box in value]
        return value

    return scaled(layout)


def resolve_font(size: int, text: str = "", family: str = "bold") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = UNICODE_FONT_CANDIDATES if "₹" in text else FONT_FAMILIES.get(family, BOLD_FONT_CANDIDATES)
    for candidate in candidates:
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default(size=size)


def fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    start_size: int,
    stroke: int,
    family: str,
) -> ImageFont.ImageFont:
    size = start_size
    while size >= 18:
        font = resolve_font(size, text, family)
        box = draw.textbbox((0, 0), text, font=font, stroke_width=stroke)
        if box[2] - box[0] <= max_width:
            return font
        size -= 2
    return resolve_font(18, text, family)


def draw_fitted(draw: ImageDraw.ImageDraw, text: str, spec: dict, default_color: str = "#FFFFFF") -> None:
    stroke = int(spec.get("stroke", 2))
    font = fit_font(
        draw,
        text,
        int(spec["max_width"]),
        int(spec["font_size"]),
        stroke,
        spec.get("font", "bold"),
    )
    xy = tuple(spec["xy"])
    anchor = spec.get("anchor", "mm")
    shadow = spec.get("shadow")
    if shadow:
        draw.text(
            (xy[0] + int(shadow[0]), xy[1] + int(shadow[1])),
            text,
            font=font,
            fill=spec.get("shadow_color", "#17120B"),
            anchor=anchor,
            align="center",
            stroke_width=stroke,
            stroke_fill=spec.get("shadow_color", "#17120B"),
        )
    extrusion = int(spec.get("extrusion", 0))
    if extrusion:
        extrusion_color = spec.get("extrusion_color", spec.get("shadow_color", "#17120B"))
        for depth in range(extrusion, 0, -1):
            draw.text(
                (xy[0] + depth, xy[1] + depth),
                text,
                font=font,
                fill=extrusion_color,
                anchor=anchor,
                align="center",
                stroke_width=stroke,
                stroke_fill=extrusion_color,
            )
    highlight = spec.get("highlight_color")
    if highlight:
        draw.text(
            (xy[0] - 2, xy[1] - 2),
            text,
            font=font,
            fill=highlight,
            anchor=anchor,
            align="center",
            stroke_width=stroke,
            stroke_fill=spec.get("stroke_color", "#111111"),
        )
    draw.text(
        xy,
        text,
        font=font,
        fill=spec.get("color", default_color),
        anchor=anchor,
        align="center",
        stroke_width=stroke,
        stroke_fill=spec.get("stroke_color", "#111111"),
    )


def draw_rm_name(draw: ImageDraw.ImageDraw, name: str, spec: dict) -> None:
    """Keep short names large and wrap long names over no more than two strong lines."""
    words = name.upper().split()
    if len(words) < 2 or spec.get("max_lines") == 1:
        draw_fitted(draw, name.upper(), spec)
        return

    start_size = int(spec["font_size"])
    max_width = int(spec["max_width"])
    full_font = resolve_font(start_size, name, spec.get("font", "display"))
    full_box = draw.textbbox((0, 0), name.upper(), font=full_font, stroke_width=int(spec.get("stroke", 1)))
    if full_box[2] - full_box[0] <= max_width:
        draw_fitted(draw, name.upper(), spec)
        return

    candidates: list[tuple[int, str, str]] = []
    for index in range(1, len(words)):
        first, second = " ".join(words[:index]), " ".join(words[index:])
        widths = []
        for line in (first, second):
            box = draw.textbbox((0, 0), line, font=full_font, stroke_width=int(spec.get("stroke", 1)))
            widths.append(box[2] - box[0])
        candidates.append((max(widths), first, second))
    _, first, second = min(candidates, key=lambda item: item[0])
    # Both lines must keep the same weight and size, even for very long names.
    shared_size = min(
        fit_font(draw, line, max_width, start_size, int(spec.get("stroke", 1)), spec.get("font", "display")).size
        for line in (first, second)
    )
    line_gap = max(18, round(shared_size * 1.04))
    first_spec = dict(spec)
    second_spec = dict(spec)
    first_spec["font_size"] = second_spec["font_size"] = shared_size
    first_spec["xy"] = [int(spec["xy"][0]), int(spec["xy"][1]) - line_gap // 2]
    second_spec["xy"] = [int(spec["xy"][0]), int(spec["xy"][1]) + line_gap // 2]
    draw_fitted(draw, first, first_spec)
    draw_fitted(draw, second, second_spec)


def clear_metadata_area(canvas: Image.Image, spec: dict) -> None:
    x1, y1, x2, y2 = spec["clear_box"]
    width, height = x2 - x1, y2 - y1
    strip = min(int(spec.get("sample_width", 32)), max(1, width // 4))
    left = canvas.crop((x1, y1, x1 + strip, y2)).resize((1, height), Image.Resampling.BOX)
    right = canvas.crop((x2 - strip, y1, x2, y2)).resize((1, height), Image.Resampling.BOX)
    gradient = Image.new("RGB", (2, height))
    gradient.paste(left, (0, 0))
    gradient.paste(right, (1, 0))
    patch = gradient.resize((width, height), Image.Resampling.BILINEAR)
    patch = patch.filter(ImageFilter.GaussianBlur(radius=float(spec.get("clear_blur", 12))))
    canvas.paste(patch, (x1, y1))


def clear_flattened_region(canvas: Image.Image, box: list[int], sample_width: int = 20) -> None:
    """Remove flattened template text by interpolating the untouched side pixels."""
    x1, y1, x2, y2 = box
    width, height = x2 - x1, y2 - y1
    strip = min(sample_width, max(1, width // 5))
    left = canvas.crop((x1, y1, x1 + strip, y2)).resize((1, height), Image.Resampling.BOX)
    right = canvas.crop((x2 - strip, y1, x2, y2)).resize((1, height), Image.Resampling.BOX)
    gradient = Image.new("RGB", (2, height))
    gradient.paste(left, (0, 0))
    gradient.paste(right, (1, 0))
    patch = gradient.resize((width, height), Image.Resampling.BILINEAR)
    patch = patch.filter(ImageFilter.GaussianBlur(radius=8))
    canvas.paste(patch, (x1, y1))


def clear_absent_metric_labels(canvas: Image.Image, supplied: dict[str, str], layout: dict) -> list[str]:
    """Hide baked optional headings and separators when their values are absent."""
    cleared: list[str] = []
    cleared_boxes = set()
    for key, boxes in layout.get("optional_metric_clear", {}).items():
        if supplied.get(key):
            continue
        for box in boxes:
            if tuple(box) not in cleared_boxes:
                clear_flattened_region(canvas, box)
                cleared_boxes.add(tuple(box))
        cleared.append(key)
    return cleared


def draw_metadata(draw: ImageDraw.ImageDraw, supplied: dict[str, str], spec: dict) -> list[str]:
    labels = {
        "bm": "BM",
        "am": "AM",
        "zm": "ZM",
        "ch": "CH",
        "zh": "ZH",
        "sh": "SH",
        "rh": "RH",
        "branch": "Branch",
        "reward_points": "Reward Points",
        "ftd_runs": "FTD Runs",
        "ftd_subscription": "FTD Subscription",
    }
    rendered: list[str] = []
    x, y = spec["start"]
    active = [key for key in spec["order"] if supplied.get(key)]
    if spec.get("rows"):
        rows = [[key for key in row if key in active] for row in spec["rows"]]
        rows = [row for row in rows if row]
    else:
        paired = [key for key in spec.get("pair_last", []) if key in active]
        rows = [[key] for key in active if key not in paired]
        if paired:
            rows.append(paired)
    available_height = max(1, int(spec["bottom"]) - int(y))
    line_height = int(spec["line_height"])
    if len(rows) > 1:
        line_height = min(line_height, available_height // (len(rows) - 1))
    font_size = min(int(spec["font_size"]), max(18, round(line_height * 0.8)))
    for row in rows:
        text = " | ".join(f"{labels[key]}: {supplied[key]}" for key in row)
        if spec.get("uppercase"):
            text = text.upper()
        line_spec = {
            "xy": [x, y],
            "max_width": spec["max_width"],
            "font_size": font_size,
            "font": spec.get("font", "regular"),
            "color": spec.get("color", "#FFFFFF"),
            "anchor": spec.get("anchor", "lm"),
            "stroke": spec.get("stroke", 0),
            "stroke_color": spec.get("color", "#FFFFFF"),
        }
        if "reward_points" in row and spec.get("highlight_reward", True):
            # Keep the optional reward line prominent while fitting all team rows.
            line_spec["color"] = "#241044"
            line_spec["font"] = "bold"
            padding = max(4, round(font_size * 0.23))
            left = x - int(spec["max_width"]) // 2 if line_spec["anchor"] == "mm" else x
            draw.rounded_rectangle(
                (left - padding, y - round(font_size * 0.56), left + int(spec["max_width"]) + padding, y + round(font_size * 0.56)),
                radius=padding,
                fill="#F5C92F",
            )
        draw_fitted(draw, text, line_spec)
        rendered.extend(row)
        y += line_height
    return rendered


def draw_shield_layout(canvas: Image.Image, spec: dict, fee_label: str | None) -> None:
    for box in spec["clear_boxes"]:
        clear_flattened_region(canvas, box)
    x0, y0, x1, y1 = spec["badge_box"]
    size = (x1 - x0, y1 - y0)
    with Image.open(ASSETS_DIR / spec["badge"]) as source:
        badge = source.convert("RGB").resize(size, Image.Resampling.LANCZOS)
    mask = Image.new("L", size, 0)
    edge = max(2, round(min(size) * .032))
    ImageDraw.Draw(mask).rectangle((edge, edge, size[0] - edge - 1, size[1] - edge - 1), fill=255)
    canvas.paste(badge, (x0, y0), mask.filter(ImageFilter.GaussianBlur(edge / 2)))
    draw = ImageDraw.Draw(canvas)
    for rule in spec["rules"]:
        draw.rectangle(rule, fill="#F3C536")
    if fee_label:
        draw_fitted(draw, fee_label, spec["label"])


def make_gradient(size: tuple[int, int], colors: tuple[str, str]) -> Image.Image:
    width, height = size
    start = tuple(int(colors[0][index:index + 2], 16) for index in (1, 3, 5))
    end = tuple(int(colors[1][index:index + 2], 16) for index in (1, 3, 5))
    angle = secrets.SystemRandom().uniform(-0.55, 0.55)
    dx, dy = math.cos(angle), math.sin(angle)
    corners = (0, width * dx, height * dy, width * dx + height * dy)
    low, high = min(corners), max(corners)
    image = Image.new("RGB", size)
    pixels = image.load()
    for y in range(height):
        for x in range(width):
            amount = ((x * dx + y * dy) - low) / max(1.0, high - low)
            amount = max(0.0, min(1.0, amount))
            pixels[x, y] = tuple(round(start[channel] * (1 - amount) + end[channel] * amount) for channel in range(3))
    glow = Image.new("RGBA", size, (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    glow_radius = int(min(size) * 0.55)
    glow_draw.ellipse(
        (width // 2 - glow_radius, -glow_radius // 2, width // 2 + glow_radius, glow_radius * 3 // 2),
        fill=(255, 255, 255, 32),
    )
    return Image.alpha_composite(image.convert("RGBA"), glow.filter(ImageFilter.GaussianBlur(28))).convert("RGB")


PORTRAIT_CACHE_VERSION = 7


def clean_portrait_edges(cutout: Image.Image) -> Image.Image:
    """Refine the silhouette's alpha and remove leftover background color."""
    import cv2
    import numpy as np

    cutout = cutout.convert("RGBA")
    cutout.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
    pixels = np.array(cutout)
    alpha = pixels[:, :, 3].copy()
    if int(alpha.min()) >= 250:
        return cutout
    x1, y1, x2, y2 = cutout.getchannel("A").getbbox() or (0, 0, 0, 0)
    # The mask can include a fully opaque strip of the old background. On
    # either side, trim a continuous pale strip only when it borders dark hair
    # (or another dark edge). Don't scan into the subject for bright pixels.
    scan_limit = min(48, max(4, round((x2 - x1) * .07)))
    for row in range(y1, y2):
        visible = np.flatnonzero(alpha[row] > 24)
        if len(visible) < 12:
            continue
        for start, step in ((int(visible[0]), 1), (int(visible[-1]), -1)):
            columns = start + step * np.arange(min(scan_limit + 6, len(visible) // 2))
            colors = pixels[row, columns, :3].astype(np.int16)
            pale = (colors.min(axis=1) >= 120) & (np.ptp(colors, axis=1) <= 78)
            end = np.flatnonzero(~pale)
            if not len(end):
                continue
            length = int(end[0])
            if not 1 <= length <= scan_limit or len(columns) < length + 4:
                continue
            inner = slice(length, length + 4)
            if (np.all(alpha[row, columns[:length + 4]] > 24)
                    and np.all(colors[inner].mean(axis=1) < 105)
                    and colors[:length].mean() - colors[inner].mean() >= 70):
                alpha[row, columns[:length]] = 0
    pixels[:, :, 3] = alpha
    # Remove single-pixel spikes and faint haze without blurring the whole mask.
    solid = (alpha >= 224).astype(np.uint8)
    median = cv2.medianBlur(alpha, 3)
    spurs = (alpha > 0) & (median <= 24)
    alpha[spurs] = median[spurs]
    soft = (alpha > 0) & (alpha < 224)
    alpha[soft] = np.rint(np.clip((alpha[soft].astype(np.float32) - 20) * (224 / 204), 0, 224)).astype(np.uint8)
    pixels[:, :, 3] = alpha
    radius = min(12, max(2, round(min(x2 - x1, y2 - y1) * .014)))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1))
    core = cv2.erode(solid, kernel)
    if not core.any():
        return Image.fromarray(pixels)
    distance, labels = cv2.distanceTransformWithLabels(
        1 - core, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL,
    )
    edge = (core == 0) & (alpha > 0) & (distance <= radius * 2.5)
    y, x = np.nonzero(edge)
    if not len(y):
        return Image.fromarray(pixels)
    nearest_colors = np.zeros((int(labels.max()) + 1, 3), dtype=np.uint8)
    nearest_colors[labels[core != 0]] = pixels[core != 0, :3]
    edge_rgb = pixels[y, x, :3].astype(np.float32)
    interior = nearest_colors[labels[y, x]].astype(np.float32)
    # Pale pixels much brighter than the adjacent subject are likely matte spill.
    # A white garment with white interior remains untouched.
    lift = edge_rgb.mean(axis=1) - interior.mean(axis=1)
    pale = edge_rgb.min(axis=1)
    spill = np.clip((lift - 22) / 66, 0, 1) * np.clip((pale - 110) / 65, 0, 1)
    # The soft fringe may be tinted rather than white. Pull unusually different
    # colors toward adjacent foreground only in the translucent transition.
    color_delta = np.max(np.abs(edge_rgb - interior), axis=1)
    soft_edge = np.clip((224 - alpha[y, x].astype(np.float32)) / 130, 0, 1)
    color_spill = np.clip((color_delta - 24) / 72, 0, 1) * soft_edge
    spill = np.maximum(spill, color_spill)
    pixels[y, x, :3] = np.rint(edge_rgb + (interior - edge_rgb) * spill[:, None]).astype(np.uint8)
    pixels[y, x, 3] = np.rint(alpha[y, x] * (1 - .55 * spill)).astype(np.uint8)
    return Image.fromarray(pixels)


def remove_portrait_background(source: Image.Image) -> Image.Image:
    alpha = source.getchannel("A")
    if alpha.getextrema()[0] < 250:
        return clean_portrait_edges(source)
    try:
        from rembg import new_session, remove
    except (ImportError, RuntimeError) as exc:
        raise RuntimeError("automatic background removal requires the rembg package") from exc
    session = new_session("u2net_human_seg")
    try:
        result = remove(
            source,
            session=session,
            alpha_matting=True,
            alpha_matting_foreground_threshold=235,
            alpha_matting_background_threshold=12,
            alpha_matting_erode_size=4,
            post_process_mask=True,
            decontaminate=True,
        )
    except Exception:
        # A basic mask is preferable to failing the entire creative if alpha matting
        # cannot solve an unusually small or low-contrast portrait.
        result = remove(source, session=session, post_process_mask=True, decontaminate=True)
    cutout = result.convert("RGBA")
    return clean_portrait_edges(cutout)


def plausible_face(face: tuple[int, int, int, int], subject_top: int, subject_height: int) -> bool:
    """Reject small face-like patterns too far down the foreground to be the head."""
    _, y, w, h = face
    return w > 0 and h > 0 and y + h / 2 - subject_top <= max(1.65 * h, .18 * subject_height)


def detect_face_box(source: Image.Image, *, full_photo: bool = False) -> tuple[int, int, int, int] | None:
    """Find a frontal or profile face in the upper foreground."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    preview = source.copy()
    preview.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
    rgb = np.asarray(preview.convert("RGB"))
    gray = cv2.equalizeHist(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY))
    alpha = np.asarray(preview.getchannel("A"))
    foreground = preview.getchannel("A").point(lambda value: 255 if value > 48 else 0).getbbox()
    if foreground is None:
        return None
    faces = []
    for model, mirrored in (("frontalface_default", False), ("profileface", False), ("profileface", True)):
        detector = cv2.CascadeClassifier(cv2.data.haarcascades + f"haarcascade_{model}.xml")
        if detector.empty():
            continue
        view = cv2.flip(gray, 1) if mirrored else gray
        for x, y, w, h in detector.detectMultiScale(view, scaleFactor=1.08, minNeighbors=5, minSize=(24, 24)):
            if mirrored:
                x = preview.width - x - w
            if ((full_photo or plausible_face((x, y, w, h), foreground[1], foreground[3] - foreground[1]))
                    and np.mean(alpha[y:y+h, x:x+w] > 64) >= 0.55):
                faces.append((x, y, w, h))
        if faces and model == "frontalface_default":
            break
    if not faces:
        return None
    face_x, face_y, face_w, face_h = max(faces, key=lambda f: int(f[2]) * int(f[3]))
    sx, sy = source.width / preview.width, source.height / preview.height
    return (round(face_x * sx), round(face_y * sy), round(face_w * sx), round(face_h * sy))


def focus_portrait(source, face):
    """Keep a face-led head-and-shoulders region when a photo has excessive headroom."""
    if face is None:
        return source, None
    x, y, w, h = face
    top = max(0, round(y - 0.52*h))
    if top < max(round(source.height * .13), round(h * .65)):
        return source, face
    left = max(0, round(x - 1.15*w))
    right = min(source.width, round(x + 2.15*w))
    bottom = min(source.height, round(y + 2.65*h))
    return source.crop((left, top, right, bottom)), (x-left, y-top, w, h)


def trim_above_head(portrait, face):
    """Drop background attached above the hair in a face-focused cutout."""
    x, y, w, h = face
    cx = x + w / 2
    mask = Image.new("L", portrait.size)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((cx - .59*w, y - .27*h, cx + .59*w, y + .75*h), fill=255)
    draw.rectangle((0, round(y + .23*h), portrait.width, portrait.height), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(max(1, h * .018)))
    portrait.putalpha(ImageChops.multiply(portrait.getchannel("A"), mask))
    return portrait


def upper_subject_box(portrait: Image.Image) -> tuple[int, int, int, int]:
    """Ignore transparent margins and keep the search above the subject's waist."""
    box = portrait.getchannel("A").point(lambda value: 255 if value > 48 else 0).getbbox()
    if box is None:
        return (0, 0, portrait.width, portrait.height)
    x1, y1, x2, y2 = box
    return x1, y1, x2, y1 + max(1, round((y2 - y1) * 0.65))


def estimate_head_crop(portrait: Image.Image) -> tuple[float, float]:
    """Estimate horizontal head center and crop depth from the upper silhouette."""
    # Work on a bounded copy: look for the first sustained widening below the head.
    alpha = portrait.getchannel("A")
    alpha.thumbnail((192, 192), Image.Resampling.BOX)
    w, h = alpha.size
    rows = [row.getbbox() for row in (alpha.crop((0, y, w, y + 1)).point(
        lambda v: 255 if v > 80 else 0) for y in range(h))]
    top = next((y for y, row in enumerate(rows) if row and row[2] - row[0] >= max(1, w * .06)), 0)
    early = [row for row in rows[top + round(h * .04):top + max(1, round(h * .13))] if row]
    centers = sorted((row[0] + row[2]) / 2 for row in early)
    widths = sorted(row[2] - row[0] for row in early)
    center = centers[len(centers) // 2] / w if centers else .5
    head_width = widths[len(widths) // 2] if widths else w * .5
    depth = min(.67, max(.28, 1.15 * portrait.width / portrait.height))
    start = top + max(1, round(h * .10))
    limit = min(h, top + round(h * .46))
    window = max(2, round(h * .03))
    for y in range(start, limit - window + 1):
        if all(row and row[2] - row[0] >= head_width * 1.45 for row in rows[y:y + window]):
            # Keep some upper chest after the silhouette widens at the shoulders.
            depth = min(.74, max(.26, (y - top) / h * 1.60 + top / h))
            break
    return center * portrait.width, max(1, depth * portrait.height)


def fit_portrait(
    portrait: Image.Image,
    frame_size: tuple[int, int],
    face: tuple[int, int, int, int] | None,
    zoom: float = 1.0,
    shift_x: float = 0.0,
    shift_y: float = 0.0,
    face_fraction: float = 0.43,
    face_position: float = 0.43,
) -> tuple[Image.Image, tuple[int, int]]:
    """Frame the head, neck and upper shoulders without fitting the whole body."""
    width, height = frame_size
    # Ignore faint segmentation residue when finding the visible subject bounds.
    subject_box = portrait.getchannel("A").point(lambda value: 255 if value > 24 else 0).getbbox()
    if subject_box is None:
        raise ValueError("background removal could not detect a person in the RM image")
    portrait = portrait.crop(subject_box)
    if face is not None and plausible_face(face, subject_box[1], portrait.height):
        face_x, face_y, face_w, face_h = face
        center_x = face_x + face_w / 2 - subject_box[0]
        center_y = face_y + face_h / 2 - subject_box[1]
        target_y = height * face_position
        scale = min(height * face_fraction / max(1, face_h), width * 0.63 / max(1, face_w))
        # Use foreground immediately above the face for headroom; an unrelated
        # raised hand or mask speck should not zoom the shot out to the torso.
        top = max(0, int(center_y - face_h * .95))
        hair = portrait.getchannel("A").crop((max(0, int(center_x - face_w * .55)), top,
            min(portrait.width, math.ceil(center_x + face_w * .55)),
            min(portrait.height, max(top + 1, int(center_y))))).point(lambda v: 255 if v > 64 else 0).getbbox()
        head_depth = center_y - (top + hair[1] if hair else max(0, center_y - face_h * .75))
        if head_depth > 0:
            scale = min(scale, (target_y - height * 0.07) / head_depth)
        scale *= zoom
        offset = (round(width / 2 - center_x * scale), round(target_y - center_y * scale))
    else:
        center_x, crop_depth = estimate_head_crop(portrait)
        scale = height * .93 / crop_depth * zoom
        offset = (round(width / 2 - center_x * scale), round(height * 0.07))
    offset = (offset[0] + round(width * shift_x), offset[1] + round(height * shift_y))
    # Render only the visible frame. Large zoom or unusually tall source photos
    # must not allocate a huge intermediate resized portrait.
    visible = portrait.transform(
        (width, height), Image.Transform.AFFINE,
        (1 / scale, 0, -offset[0] / scale, 0, 1 / scale, -offset[1] / scale),
        resample=Image.Resampling.BICUBIC,
    )
    if zoom == 1.0 and shift_x == 0.0 and shift_y == 0.0 and visible.getchannel("A").getextrema()[1] <= 24:
        raise ValueError("No visible subject in the photo frame. Try a closer portrait or another background removal engine.")
    return visible, (0, 0)


def prepare_portrait(portrait_path: Path, portrait_cache: Path | None, pre_cut: bool):
    metadata_path = portrait_cache.with_suffix(".json") if portrait_cache else None
    metadata = json.loads(metadata_path.read_text()) if metadata_path and metadata_path.is_file() else {}
    if portrait_cache and portrait_cache.is_file() and metadata.get("framing_version") == PORTRAIT_CACHE_VERSION:
        with Image.open(portrait_cache) as source:
            portrait = source.convert("RGBA")
        face = metadata["face"]
    else:
        with Image.open(portrait_path) as source:
            portrait = ImageOps.exif_transpose(source).convert("RGBA")
        face = None
        if not pre_cut and portrait.getchannel("A").getextrema()[0] >= 250:
            original_face = detect_face_box(portrait, full_photo=True)
            focused, face = focus_portrait(portrait, original_face)
            if focused is not portrait:
                portrait = focused
            else:
                face = None
        if not pre_cut:
            old_width, old_height = portrait.size
            portrait.thumbnail((1100, 1100), Image.Resampling.LANCZOS)
            if face is not None:
                face = tuple(round(value * ratio) for value, ratio in
                             zip(face, (portrait.width/old_width, portrait.height/old_height)*2))
            portrait = remove_portrait_background(portrait)
            if face is not None:
                portrait = trim_above_head(portrait, face)
                x, y, w, h = face
                center = portrait.getchannel("A").crop((x+w//4, y+h//4, x+3*w//4, y+3*h//4))
                histogram = center.histogram()
                if sum(histogram[96:]) < center.width * center.height * .55:
                    raise ValueError("Background removal lost the detected face. Try cropping closer to the RM or choose another engine.")
        if face is None:
            upper = upper_subject_box(portrait)
            face = detect_face_box(portrait.crop(upper))
            if face is not None:
                face = face[0] + upper[0], face[1] + upper[1], face[2], face[3]
            else:
                portrait, face = focus_portrait(portrait, detect_face_box(portrait, full_photo=True))
                if face is not None:
                    portrait = trim_above_head(portrait, face)
        if portrait_cache:
            portrait_cache.parent.mkdir(parents=True, exist_ok=True)
            portrait.save(portrait_cache, format="PNG")
            metadata_path.write_text(json.dumps({"face": face, "framing_version": PORTRAIT_CACHE_VERSION}))
    return portrait, face


def place_portrait(
    canvas: Image.Image,
    portrait_path: Path,
    box: list[int],
    radius: int,
    gradient_name: str,
    shape: str = "rectangle",
    background: str = "template",
    zoom: float = 1.0,
    shift_x: float = 0.0,
    shift_y: float = 0.0,
    portrait_cache: Path | None = None,
    pre_cut: bool = False,
    prepared=None,
) -> None:
    x1, y1, x2, y2 = box
    width, height = x2 - x1, y2 - y1
    portrait, face = prepared if prepared is not None else prepare_portrait(portrait_path, portrait_cache, pre_cut)
    portrait, offset = fit_portrait(portrait, (width, height), face, zoom, shift_x, shift_y)

    fitted = (
        canvas.crop((x1, y1, x2, y2)).convert("RGBA")
        if background == "template"
        else make_gradient((width, height), GRADIENT_PALETTES[gradient_name]).convert("RGBA")
    )
    shadow_alpha = Image.new("L", (width, height), 0)
    shadow_alpha.paste(portrait.getchannel("A"), (offset[0] + 5, offset[1] + 7))
    shadow_alpha = shadow_alpha.filter(ImageFilter.GaussianBlur(10))
    shadow = Image.new("RGBA", (width, height), (0, 0, 0, 105))
    fitted.alpha_composite(Image.composite(shadow, Image.new("RGBA", (width, height)), shadow_alpha))
    fitted.alpha_composite(portrait, offset)
    mask = Image.new("L", (width, height), 0)
    mask_draw = ImageDraw.Draw(mask)
    if shape == "circle":
        mask_draw.ellipse((0, 0, width - 1, height - 1), fill=255)
    else:
        mask_draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
    clipped_alpha = ImageChops.multiply(portrait.getchannel("A"), mask)
    if sum(clipped_alpha.histogram()[96:]) < max(16, width * height * .005):
        raise ValueError("No visible subject in the photo frame. Reset framing or try a closer portrait.")
    canvas.paste(fitted.convert("RGB"), (x1, y1), mask)




def automatic_output(directory: Path, name: str, runs: int | None, broker: str = "HDFC") -> Path:
    safe_name = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "rm"
    if broker == "SMC":
        return directory / f"smc-rain-of-rewards-{safe_name}.png"
    metric = f"-{runs}-runs" if runs is not None else ""
    return directory / f"hdfc-year-end-bonanza-{safe_name}{metric}.png"


def main() -> int:
    args = parse_args()
    if not 0.25 <= args.portrait_zoom <= 4.0 or not -1.5 <= args.portrait_x <= 1.5 or not -1.5 <= args.portrait_y <= 1.5:
        raise ValueError("Portrait zoom must be 0.25–4.0; position offsets must be -1.5–1.5")
    if args.image is not None and not args.image.is_file():
        raise ValueError(f"RM image does not exist: {args.image}")
    rm_name = args.rm_name.strip()

    runs = runs_as_int(args.total_runs) if args.total_runs is not None else None
    layouts = json.loads(LAYOUTS_PATH.read_text(encoding="utf-8"))
    if args.broker == "HDFC" and runs is None:
        slab = args.slab or "Slab 1"
        layout = layouts[slab]
    else:
        slab, layout = select_layout(layouts, runs or 0, args.broker)
    template_path = ASSETS_DIR / layout["template"]
    canvas = Image.open(template_path).convert("RGB")
    layout = scale_layout(layout, canvas.size)
    for box in layout.get("clear_boxes", []):
        clear_flattened_region(canvas, box)
    gradient_name = args.gradient or secrets.choice(tuple(GRADIENT_PALETTES))
    if args.image is not None:
        place_portrait(
            canvas, args.image, layout["photo_box"], int(layout.get("photo_radius", 8)),
            gradient_name, layout.get("photo_shape", "rectangle"), layout.get("photo_background", "template"),
            args.portrait_zoom, args.portrait_x, args.portrait_y, args.portrait_cache, args.pre_cut,
        )
    if args.portrait_preview:
        output = args.output
        if output is None:
            raise ValueError("Portrait preview requires --output")
        preview = canvas.crop(tuple(layout["photo_box"]))
        preview.thumbnail((640, 640), Image.Resampling.LANCZOS)
        preview.save(output, format="PNG")
        print(json.dumps({"slab": slab}))
        return 0

    supplied = {
        "total_runs": args.total_runs.strip() if args.total_runs is not None else None,
        "total_fees": args.total_fees,
        "reward_points": args.reward_points,
        "ftd_runs": args.ftd_runs,
        "ftd_subscription": args.ftd_subscription,
        "bm": args.bm,
        "am": args.am,
        "zm": args.zm,
        "ch": args.ch,
        "zh": args.zh,
        "sh": args.sh,
        "rh": args.rh,
        "branch": args.branch,
    }
    supplied = {key: str(value).strip() for key, value in supplied.items() if value is not None and str(value).strip()}
    cleared_metrics = clear_absent_metric_labels(canvas, supplied, layout)

    shield = layout.get("shield_layout")
    fee_key = "total_fees" if supplied.get("total_fees") else "ftd_subscription"
    if shield:
        draw_shield_layout(canvas, shield, ("TOTAL FEES" if fee_key == "total_fees" else "FTD FEES")
                           if supplied.get(fee_key) else None)
    draw = ImageDraw.Draw(canvas)
    if rm_name:
        draw_rm_name(draw, rm_name, (shield or layout)["name"])
    rendered: list[str] = draw_metadata(draw, supplied, (shield or layout)["metadata"])
    if shield and (fee := supplied.get(fee_key)):
        fee = re.sub(r"\s+FTD\s*$", "", fee, flags=re.I).strip()
        thousands = re.fullmatch(r"([₹$]?\s*)(\d{1,18}(?:\.\d{1,6})?)\s*k", fee, re.I)
        if thousands:
            amount = format(Decimal(thousands[2]) * 1000, ",f")
            fee = thousands[1] + (amount.rstrip("0").rstrip(".") if "." in amount else amount)
        draw_fitted(draw, fee, shield["value"])
        rendered.append(fee_key)
    unsupported: list[str] = []
    for key in ("total_runs", "total_fees", "reward_points"):
        value = supplied.get(key)
        if shield and key in ("total_runs", "total_fees"):
            continue
        if not value or key in rendered:
            continue
        spec = layout["values"].get(key)
        if spec is None:
            continue
        if key == "total_fees" and layout.get("fee_format") != "raw":
            value = normalize_fee_value(value)
        display_value = f"{spec.get('prefix', '')}{value}{spec.get('suffix', '')}"
        draw_fitted(draw, display_value, spec)
        rendered.append(key)

    if "extra_metadata" in layout:
        # Keep the six primary fields in order. Pack only supplied extras
        # into the footer so missing values don't leave empty rows.
        extras = [key for key in ("branch", "sh", "zh", "am", "zm", "ftd_runs", "ftd_subscription")
                  if supplied.get(key) and key not in rendered]
        rows = [extras[index:index + 3] for index in range(0, len(extras), 3)]
        if supplied.get("reward_points") and "reward_points" not in rendered:
            if rows and len(rows[-1]) < 3:
                rows[-1].append("reward_points")
            else:
                rows.append(["reward_points"])
        rendered.extend(draw_metadata(draw, supplied, {
            **layout["extra_metadata"], "rows": rows, "order": [key for row in rows for key in row],
            "highlight_reward": False,
        }))
    unsupported.extend(key for key in supplied if key not in rendered and not (shield and key == "total_runs"))
    output = args.output or automatic_output(args.output_dir, rm_name, runs, args.broker)
    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.suffix.lower() != ".png":
        output = output.with_suffix(".png")
    canvas.save(output, format="PNG", compress_level=3)
    print(json.dumps({
        "output": str(output),
        "slab": slab,
        "template": str(template_path),
        "gradient": gradient_name if layout.get("photo_background") != "template" else None,
        "contest": layout.get("contest", "HDFC Year End Bonanza"),
        "broker": args.broker,
        "fee_shield": bool(shield),
        "background_removed": args.image is not None,
        "rendered_fields": rendered,
        "unsupported_fields": unsupported,
        "cleared_optional_metrics": cleared_metrics,
    }, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)
