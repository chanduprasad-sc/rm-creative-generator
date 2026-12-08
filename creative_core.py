"""Shared extraction, caption formatting and rendering for Streamlit and Slack."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any

import requests

APP_DIR = Path(__file__).resolve().parent
RENDERER = APP_DIR / "renderer" / "generate_creative.py"
ALLOWED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
MAX_UPLOAD_BYTES = 12 * 1024 * 1024
CONTESTS = {"HDFC": "HDFC Year End Bonanza", "SMC": "SMC Rain of Rewards"}

EXTRACTION_TOOL = {
    "name": "extract_creative_details",
    "description": (
        "Extract only the approved fields needed for an RM appreciation creative. "
        "Ignore greetings, commentary, targets, dates, phone numbers, and all other content."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "rm_name": {"type": "string", "description": "Relationship Manager name"},
            "total_runs": {"type": ["integer", "null"], "minimum": 0},
            "bm": {"type": ["string", "null"], "description": "Branch Manager name"},
            "am": {"type": ["string", "null"], "description": "Area Manager name (SMC)"},
            "zm": {"type": ["string", "null"], "description": "Zonal Manager name (SMC); distinct from ZH"},
            "ch": {"type": ["string", "null"], "description": "Cluster Head name"},
            "zh": {"type": ["string", "null"], "description": "Zonal Head name"},
            "rh": {"type": ["string", "null"], "description": "Regional Head name"},
            "sh": {"type": ["string", "null"], "description": "State Head name"},
            "branch": {"type": ["string", "null"]},
            "total_fees": {"type": ["string", "null"], "description": "Total fees, subs fees, subscription fees or subscription value; retain the supplied amount and units"},
            "reward_points": {"type": ["string", "null"]},
            "ftd_runs": {"type": ["string", "null"]},
            "ftd_subscription": {"type": ["string", "null"]},
        },
        "required": ["rm_name"],
        "additionalProperties": False,
    },
}


class CreativeError(RuntimeError):
    """A user-facing generation failure."""


def clean_value(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = re.sub(r"\s+", " ", str(value)).strip()
    return cleaned or None


def caption_number(value: Any) -> str | None:
    """Group numeric values for readability without changing their amount or unit."""
    text = clean_value(value)
    if text is None:
        return None
    number = re.fullmatch(r"([₹$]?\s*)(\d[\d,]*)(\.\d+)?", text)
    if not number:
        return text
    digits = number[2].replace(",", "")
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while head:
            groups.insert(0, head[-2:])
            head = head[:-2]
        digits = ",".join([*groups, tail])
    return f"{number[1]}{digits}{number[3] or ''}"


def format_fee(value: Any) -> str | None:
    """Expand common fee shorthand without changing its currency."""
    text = clean_value(value)
    if text is None:
        return None
    amount = re.fullmatch(r"([₹$]?)\s*([0-9]{1,24}(?:\.[0-9]{1,12})?)\s*(k|l|lakhs?)?(?:\s*/-)?", text, re.IGNORECASE)
    if amount:
        symbol, digits, unit = amount.groups()
        if unit:
            with localcontext() as context:
                context.prec = 42
                digits = format(Decimal(digits).scaleb(3 if unit.lower() == "k" else 5), "f")
            if "." in digits:
                digits = digits.rstrip("0").rstrip(".")
        text = symbol + digits
    return caption_number(text)


def build_whatsapp_caption(details: dict[str, Any], broker: str) -> str:
    """Build a factual, WhatsApp-formatted caption without another AI request."""
    if broker not in CONTESTS:
        raise ValueError("Unsupported broker for caption")
    title = "Year End Bonanza" if broker == "HDFC" else "Rain of Rewards"
    name = clean_value(details["rm_name"])
    branch = clean_value(details.get("branch"))
    greeting = f"Congratulations to *{name}*"
    if branch:
        greeting += f" from *{branch}*"
    greeting += "! 👏"
    sections = [f"*{title} — {broker}* 🏆✨", greeting]
    achievements = []
    runs = caption_number(details.get("total_runs"))
    fees = format_fee(details.get("total_fees"))
    rewards = caption_number(details.get("reward_points"))
    if runs is not None:
        achievements.append(f"🏏 Total runs: *{runs}*")
    if fees is not None:
        achievements.append(f"💰 Subscription fees: *{fees}*")
    if rewards is not None:
        achievements.append(f"🎁 Reward points: *{rewards}*")
    if achievements:
        sections.append("\n".join(achievements))
    ftd = []
    for key, label in (("ftd_runs", "FTD runs"), ("ftd_subscription", "FTD subscription")):
        value = format_fee(details.get(key)) if key == "ftd_subscription" else caption_number(details.get(key))
        if value is not None:
            ftd.append(f"📊 {label}: *{value}*")
    if ftd:
        sections.append("\n".join(ftd))
    roles = ("bm", "ch", "sh", "rh", "zh", "am", "zm") if broker == "HDFC" else ("bm", "am", "zm", "ch", "sh", "rh", "zh")
    team = []
    for role in roles:
        value = clean_value(details.get(role))
        if value is not None:
            team.append(f"{role.upper()}: *{value}*")
    if team:
        sections.append("\n".join(team))
    sections.append("Fantastic effort—keep the momentum going! 🚀")
    sections.append("#BasketYearEndBonanza" if broker == "HDFC" else "#RainOfRewards #SMC")
    return "\n\n".join(sections)


def extract_with_claude(
    details_text: str, broker: str = "HDFC", require_runs: bool = True, *,
    api_key: str, model: str, on_usage=None,
) -> dict[str, Any]:
    if not api_key:
        raise CreativeError("ANTHROPIC_API_KEY has not been configured.")
    payload = {
        "model": model,
        "max_tokens": 500,
        "system": (
            "You extract fields for an Indian RM performance poster. Never infer or invent missing "
            "values. Interpret RM as relationship manager, BM as branch manager, CH as cluster head, "
            "ZH as zonal head, RH as regional head, SH as state head, AM as area manager, and ZM as "
            "zonal manager. Never substitute AM or ZM for CH, RH or ZH. Treat runs as total_runs "
            "unless explicitly labelled FTD runs. Subs fees and subscription fees mean total_fees. "
            f"The selected broker is {broker}. Extract all supplied approved fields, including FTD "
            "values and manager roles. Omit runs and other fields if not supplied; never invent them. "
            "Call the supplied tool exactly once."
        ),
        "messages": [{"role": "user", "content": details_text}],
        "tools": [EXTRACTION_TOOL],
        "tool_choice": {"type": "tool", "name": EXTRACTION_TOOL["name"]},
    }
    if model == "claude-sonnet-5-5":
        # Sonnet 5.5 rejects forced tool choice. Strict inputs preserve the
        # extraction schema; the non-negative run check below still applies.
        schema = EXTRACTION_TOOL["input_schema"]
        properties = {name: {k: v for k, v in field.items() if k != "minimum"}
                      for name, field in schema["properties"].items()}
        payload.update(
            tools=[{**EXTRACTION_TOOL, "strict": True,
                    "input_schema": {**schema, "properties": properties}}],
            tool_choice={"type": "auto"},
            thinking={"type": "between_tools"},
            output_config={"effort": "low"},
        )

    try:
        response = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json=payload,
            timeout=60,
        )
    except requests.RequestException as exc:
        raise CreativeError(f"Could not reach Claude: {exc}") from exc

    if not response.ok:
        try:
            message = response.json().get("error", {}).get("message", response.text)
        except ValueError:
            message = response.text
        raise CreativeError(f"Claude API error: {message}")

    body = response.json()
    if on_usage is not None and "usage" in body:
        on_usage(body.get("model") or model, body["usage"])
    tool_blocks = [block for block in body.get("content", []) if block.get("type") == "tool_use"]
    if not tool_blocks:
        raise CreativeError("Claude did not return the required structured details.")

    data = tool_blocks[0].get("input", {})
    rm_name = clean_value(data.get("rm_name"))
    if not rm_name:
        raise CreativeError("Could not find the RM name in the supplied text.")
    # Prefer a clearly labeled, unambiguous input over model extraction.
    # Anchoring the entire line excludes FTD runs, dates and trailing notes.
    explicit_runs = {int(value.replace(",", "")) for value in re.findall(
        r"^[ \t]*(?:total[ \t]+)?runs[ \t]*:[ \t]*([0-9]+(?:,[0-9]+)*)[ \t]*\r?$",
        details_text, flags=re.IGNORECASE | re.MULTILINE,
    )}
    if len(explicit_runs) > 1:
        raise CreativeError("The message lists different total runs. Please include only one total runs value.")
    raw_runs = next(iter(explicit_runs)) if explicit_runs else data.get("total_runs")
    total_runs = None
    if raw_runs is not None and str(raw_runs).strip():
        cleaned_runs = str(raw_runs).replace(",", "").strip()
        if not re.fullmatch(r"\d+", cleaned_runs):
            raise CreativeError("Runs must be a non-negative whole number.")
        total_runs = int(cleaned_runs)
    if require_runs and broker == "HDFC" and total_runs is None:
        raise CreativeError("Please include the total runs for HDFC.")

    approved = {
        "rm_name": rm_name,
        "total_runs": total_runs,
        "bm": clean_value(data.get("bm")),
        "am": clean_value(data.get("am")),
        "zm": clean_value(data.get("zm")),
        "ch": clean_value(data.get("ch")),
        "zh": clean_value(data.get("zh")),
        "rh": clean_value(data.get("rh")),
        "sh": clean_value(data.get("sh")),
        "branch": clean_value(data.get("branch")),
        "total_fees": clean_value(data.get("total_fees")),
        "reward_points": clean_value(data.get("reward_points")),
        "ftd_runs": clean_value(data.get("ftd_runs")),
        "ftd_subscription": clean_value(data.get("ftd_subscription")),
    }
    return approved


def render_creative(photo_path: Path, details: dict[str, Any], output_path: Path, framing: dict[str, float] | None = None, portrait_cache: Path | None = None, broker: str = "HDFC") -> dict[str, Any]:
    command = [
        sys.executable,
        str(RENDERER),
        "--image",
        str(photo_path),
        "--rm-name",
        details["rm_name"],
        "--broker",
        broker,
        "--output",
        str(output_path),
    ]
    if details.get("total_runs") is not None:
        command.extend(["--total-runs", str(details["total_runs"])])
    flags = {
        "bm": "--bm",
        "am": "--am",
        "zm": "--zm",
        "ch": "--ch",
        "zh": "--zh",
        "rh": "--rh",
        "sh": "--sh",
        "branch": "--branch",
        "total_fees": "--total-fees",
        "reward_points": "--reward-points",
        "ftd_runs": "--ftd-runs",
        "ftd_subscription": "--ftd-subscription",
    }
    for key, flag in flags.items():
        value = format_fee(details.get(key)) if key in ("total_fees", "ftd_subscription") else details.get(key)
        if value:
            command.extend([flag, str(value)])
    for key, flag in {"zoom": "--portrait-zoom", "x": "--portrait-x", "y": "--portrait-y"}.items():
        command.extend([flag, str((framing or {}).get(key, 1.0 if key == "zoom" else 0.0))])
    if portrait_cache is not None:
        command.extend(["--portrait-cache", str(portrait_cache)])

    environment = os.environ.copy()
    environment.setdefault("NUMBA_CACHE_DIR", "/tmp/year-end-rembg-numba")
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=240,
            env=environment,
        )
    except subprocess.TimeoutExpired as exc:
        raise CreativeError("Image processing timed out. Please try a smaller or clearer portrait.") from exc
    if result.returncode != 0:
        message = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "Image rendering failed."
        raise CreativeError(message)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {"output": str(output_path)}
