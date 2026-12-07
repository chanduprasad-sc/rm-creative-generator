#!/usr/bin/env python3
"""Streamlit Community Cloud entrypoint for the RM Creative Generator."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import requests
import streamlit as st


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


def secret(name: str, default: str = "") -> str:
    try:
        value = st.secrets.get(name, default)
    except FileNotFoundError:
        value = default
    return str(value).strip()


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
    fees = caption_number(details.get("total_fees"))
    rewards = caption_number(details.get("reward_points"))
    if broker == "HDFC" and runs is not None:
        achievements.append(f"🏏 Total runs: *{runs}*")
    if fees is not None:
        achievements.append(f"💰 Subscription fees: *{fees}*")
    if rewards is not None:
        achievements.append(f"🎁 Reward points: *{rewards}*")
    if achievements:
        sections.append("\n".join(achievements))
    roles = ("bm", "ch", "sh", "rh", "zh") if broker == "HDFC" else ("bm", "am", "zm")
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


def extract_with_claude(details_text: str, broker: str = "HDFC") -> dict[str, Any]:
    api_key = secret("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise CreativeError("ANTHROPIC_API_KEY has not been added to the app's Streamlit secrets.")

    model = secret("CLAUDE_MODEL", "claude-haiku-4-5-20251001")
    payload = {
        "model": model,
        "max_tokens": 500,
        "system": (
            "You extract fields for an Indian RM performance poster. Never infer or invent missing "
            "values. Interpret RM as relationship manager, BM as branch manager, CH as cluster head, "
            "ZH as zonal head, RH as regional head, SH as state head, AM as area manager, and ZM as "
            "zonal manager. Never substitute AM or ZM for CH, RH or ZH. Treat runs as total_runs "
            "unless explicitly labelled FTD runs. Subs fees and subscription fees mean total_fees. "
            f"The selected broker is {broker}. Runs are required for HDFC but optional for SMC; "
            "omit runs if not supplied. Call the supplied tool exactly once."
        ),
        "messages": [{"role": "user", "content": details_text}],
        "tools": [EXTRACTION_TOOL],
        "tool_choice": {"type": "tool", "name": EXTRACTION_TOOL["name"]},
    }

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
    tool_blocks = [block for block in body.get("content", []) if block.get("type") == "tool_use"]
    if not tool_blocks:
        raise CreativeError("Claude did not return the required structured details.")

    data = tool_blocks[0].get("input", {})
    rm_name = clean_value(data.get("rm_name"))
    if not rm_name:
        raise CreativeError("Could not find the RM name in the supplied text.")
    raw_runs = data.get("total_runs")
    total_runs = None
    if raw_runs is not None and str(raw_runs).strip():
        cleaned_runs = str(raw_runs).replace(",", "").strip()
        if not re.fullmatch(r"\d+", cleaned_runs):
            raise CreativeError("Runs must be a non-negative whole number.")
        total_runs = int(cleaned_runs)
    if broker == "HDFC" and total_runs is None:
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
        if details.get(key):
            command.extend([flag, str(details[key])])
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


def generate(photo_bytes: bytes, suffix: str, details_text: str, framing: dict[str, float] | None = None, broker: str = "HDFC") -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="rm-creative-") as temp_name:
        temp_dir = Path(temp_name)
        photo_path = temp_dir / f"portrait{suffix}"
        output_path = temp_dir / "creative.png"
        photo_path.write_bytes(photo_bytes)
        normalized_text = details_text.strip()
        model = secret("CLAUDE_MODEL", "claude-haiku-4-5-20251001")
        cached = st.session_state.get("parsed_details", {})
        if cached.get("text") == normalized_text and cached.get("model") == model and cached.get("broker") == broker:
            details = cached["details"]
        else:
            details = extract_with_claude(normalized_text, broker)
            st.session_state["parsed_details"] = {"text": normalized_text, "model": model, "broker": broker, "details": details}
        portrait_cache = temp_dir / "cutout.png"
        previous = st.session_state.get("result", {})
        if previous.get("source_photo") == photo_bytes and previous.get("cutout"):
            portrait_cache.write_bytes(previous["cutout"])
            portrait_cache.with_suffix(".json").write_text(previous["cutout_metadata"])
        summary = render_creative(photo_path, details, output_path, framing, portrait_cache, broker)
        return {
            "image": output_path.read_bytes(),
            "details": details,
            "slab": summary.get("slab"),
            "gradient": summary.get("gradient"),
            "unsupported_fields": summary.get("unsupported_fields", []),
            "source_photo": photo_bytes,
            "source_suffix": suffix,
            "cutout": portrait_cache.read_bytes(),
            "cutout_metadata": portrait_cache.with_suffix(".json").read_text(),
            "contest": CONTESTS[broker],
            "broker": broker,
            "caption": build_whatsapp_caption(details, broker),
        }


st.set_page_config(page_title="RM Creative Generator", page_icon="🏆", layout="centered")

st.title("RM Creative Generator")
broker = st.selectbox("Choose broker", ["HDFC", "SMC"], key="selected_broker")
st.caption(CONTESTS[broker])
st.caption("Upload an RM portrait and paste the performance details. Only supplied fields appear on the poster.")
if st.session_state.get("result", {}).get("broker", "HDFC") != broker:
    st.session_state.pop("result", None)
    st.session_state["portrait_zoom"] = 1.0
    st.session_state["portrait_x"] = 0
    st.session_state["portrait_y"] = 0

def reset_photo_framing() -> None:
    st.session_state["portrait_zoom"] = 1.0
    st.session_state["portrait_x"] = 0
    st.session_state["portrait_y"] = 0


st.session_state.setdefault("portrait_zoom", 1.0)
st.session_state.setdefault("portrait_x", 0)
st.session_state.setdefault("portrait_y", 0)
framing = {
    "zoom": st.session_state["portrait_zoom"],
    "x": st.session_state["portrait_x"] / 100,
    "y": st.session_state["portrait_y"] / 100,
}

with st.form(f"creative_form_{broker}"):
    photo = st.file_uploader("RM photo", type=["jpg", "jpeg", "png", "webp"])
    details_text = st.text_area(
        "Creative details",
        height=190,
        placeholder=(
            "RM: Prateek Kulkarni\n"
            "Runs: 100\n"
            "Total fees: 100000\n"
            "Branch: Pimpri Town\n"
            "BM: Aakash Borse\n"
            "CH: Sidheshwar Kale\n"
            "RH: Rohit Rakibe"
        ) if broker == "HDFC" else (
            "RM: Puspendu Ghosal\n"
            "BM: Anirban Ganguly\n"
            "AM: Rana Chatterjee\n"
            "ZM: Mr. Pulin Behari Das\n"
            "Branch: WBL - KOL - Poddar Court - 3\n"
            "Subs fees: 1400"
        ),
    )
    submitted = st.form_submit_button("Generate creative", type="primary", use_container_width=True)

if submitted:
    if photo is None:
        st.error("Please upload an RM photograph.")
    elif len(details_text.strip()) < 3:
        st.error("Please enter the RM name and creative details.")
    else:
        photo_bytes = photo.getvalue()
        suffix = Path(photo.name).suffix.lower()
        if suffix not in ALLOWED_SUFFIXES:
            st.error("Upload a JPG, PNG, or WEBP photograph.")
        elif len(photo_bytes) > MAX_UPLOAD_BYTES:
            st.error("The photograph must be smaller than 12 MB.")
        else:
            try:
                with st.spinner("Removing the background and generating the creative…"):
                    st.session_state["result"] = generate(photo_bytes, suffix, details_text, framing, broker)
            except CreativeError as exc:
                st.error(str(exc))
            except Exception as exc:
                st.error(f"Unexpected error: {exc}")

result = st.session_state.get("result")
if result:
    preview = st.empty()
    with st.expander("Adjust photo", expanded=True):
        st.slider("Zoom", 0.25, 4.0, step=0.05, format="%.2f×", key="portrait_zoom")
        st.slider("Move left / right", -150, 150, step=1, key="portrait_x")
        st.slider("Move up / down", -150, 150, step=1, key="portrait_y")
        framing = {"zoom": st.session_state["portrait_zoom"], "x": st.session_state["portrait_x"] / 100, "y": st.session_state["portrait_y"] / 100}
        controls = st.columns(2)
        apply_framing = controls[0].button("Update photo", type="primary", use_container_width=True)
        reset_framing = controls[1].button("Reset framing", on_click=reset_photo_framing, use_container_width=True)
    if (apply_framing or reset_framing) and result.get("source_photo"):
        try:
            with st.spinner("Updating photo framing…"), tempfile.TemporaryDirectory(prefix="rm-reframe-") as temp_name:
                temp_dir = Path(temp_name)
                photo_path = temp_dir / f"portrait{result['source_suffix']}"
                photo_path.write_bytes(result["source_photo"])
                output_path = temp_dir / "creative.png"
                portrait_cache = temp_dir / "cutout.png"
                if result.get("cutout"):
                    portrait_cache.write_bytes(result["cutout"])
                    portrait_cache.with_suffix(".json").write_text(result["cutout_metadata"])
                summary = render_creative(photo_path, result["details"], output_path, framing, portrait_cache, broker)
                result["image"] = output_path.read_bytes()
                result["cutout"] = portrait_cache.read_bytes()
                result["cutout_metadata"] = portrait_cache.with_suffix(".json").read_text()
                result["unsupported_fields"] = summary.get("unsupported_fields", [])
        except CreativeError as exc:
            st.error(str(exc))
    preview.image(result["image"], use_container_width=True)
    safe_name = re.sub(r"[^a-z0-9]+", "-", result["details"]["rm_name"].lower()).strip("-") or "rm"
    st.download_button(
        "Download PNG",
        data=result["image"],
        file_name=(f"hdfc-year-end-bonanza-{safe_name}-{result['details']['total_runs']}-runs.png" if broker == "HDFC" else f"smc-rain-of-rewards-{safe_name}.png"),
        mime="image/png",
        type="primary",
        use_container_width=True,
    )
    # Rebuild from this result's details, including results created before captions
    # were added. Framing changes never call the language model or change the facts.
    result["caption"] = build_whatsapp_caption(result["details"], result.get("broker", broker))
    st.subheader("WhatsApp caption")
    st.caption("Use the copy icon at the top-right of the caption, then paste it into WhatsApp with your image.")
    st.code(result["caption"], language=None, wrap_lines=True)
    if result.get("unsupported_fields"):
        st.info("These supplied fields do not have a place in this template: " + ", ".join(result["unsupported_fields"]))
