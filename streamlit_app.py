#!/usr/bin/env python3
"""Streamlit Community Cloud entrypoint for the RM Creative Generator."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import requests
import streamlit as st
from streamlit.components.v1 import html as component_html
from streamlit.components.v2 import component as register_component
from usage_tracking import record_event
from claude_usage import summarize_usage


APP_DIR = Path(__file__).resolve().parent
RENDERER = APP_DIR / "renderer" / "generate_creative.py"
ALLOWED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
MAX_UPLOAD_BYTES = 12 * 1024 * 1024
CONTESTS = {"HDFC": "HDFC Year End Bonanza", "SMC": "SMC Rain of Rewards"}
OPERATOR_NAMES = ("Thejus", "Mansi", "Deepak", "Manoj", "Anuj", "Praful", "Twinkle")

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
        value = caption_number(details.get(key))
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


def render_copy_caption(caption: str) -> None:
    """A prominent clipboard control; copying happens locally in the browser."""
    # Keep caption contents out of HTML/script syntax, including literal </script>.
    serialized = json.dumps(caption, ensure_ascii=True).replace("<", "\\u003c")
    component_html("""
    <style>
      body { margin:0; font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }
      button { width:100%; min-height:52px; padding:12px 20px; border:0; border-radius:10px;
        background:#F3B532; color:#21180A; font-size:18px; font-weight:700; cursor:pointer;
        display:flex; align-items:center; justify-content:center; gap:10px; }
      button:hover { background:#FFCA58; }
      button:focus-visible { outline:3px solid #388BFD; outline-offset:-3px; }
      button.copied { background:#89D9A5; }
      #status { margin:8px 0 0; font-size:13px; line-height:18px; color:#8190A5; }
    </style>
    <button type="button" id="copy-caption" aria-label="Copy WhatsApp caption to clipboard">
      <span aria-hidden="true">📋</span> Copy caption
    </button>
    <p id="status" role="status" aria-live="polite"></p>
    <script>
    const caption = """ + serialized + """;
    const button = document.getElementById('copy-caption');
    const status = document.getElementById('status');
    button.addEventListener('click', async () => {
      let copied = false;
      // The synchronous selection fallback also works in many embedded browsers
      // where iframe policies block the newer Clipboard API.
      const field = document.createElement('textarea');
      field.value = caption;
      field.setAttribute('readonly', '');
      field.style.cssText = 'position:fixed;left:0;top:0;width:1px;height:1px;opacity:0;';
      document.body.appendChild(field);
      field.focus();
      field.select();
      field.setSelectionRange(0, field.value.length);
      try { copied = document.execCommand('copy'); } catch (_) {}
      field.remove();
      if (!copied && navigator.clipboard && window.isSecureContext) {
        try { await navigator.clipboard.writeText(caption); copied = true; } catch (_) {}
      }
      if (copied) {
        button.textContent = '✓ Caption copied';
        button.classList.add('copied');
        status.textContent = 'Ready to paste into WhatsApp.';
      } else {
        status.textContent = 'Your browser blocked copying. Use the copy icon in the caption below, or select its text and copy.';
      }
      button.focus();
    });
    </script>
    """, height=108, scrolling=False)


def extract_with_claude(details_text: str, broker: str = "HDFC", require_runs: bool = True) -> dict[str, Any]:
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
            f"The selected broker is {broker}. Extract all supplied approved fields, including FTD "
            "values and manager roles. Omit runs and other fields if not supplied; never invent them. "
            "Call the supplied tool exactly once."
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
    if "usage" in body:
        st.session_state["last_claude_usage"] = summarize_usage(
            body.get("model") or model, body["usage"], secret("USD_INR_RATE", "93")
        )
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


def generate(photo_bytes: bytes | None, suffix: str, details_text: str, framing: dict[str, float] | None = None, broker: str = "HDFC", want_image: bool = True, want_caption: bool = True) -> dict[str, Any]:
    if not want_image and not want_caption:
        raise CreativeError("Select at least one output: image or caption.")
    if want_image and not photo_bytes:
        raise CreativeError("Please upload an RM photograph to generate an image.")
    normalized_text = details_text.strip()
    model = secret("CLAUDE_MODEL", "claude-haiku-4-5-20251001")
    cached = st.session_state.get("parsed_details", {})
    if cached.get("text") == normalized_text and cached.get("model") == model and cached.get("broker") == broker:
        details = cached["details"]
        st.session_state["last_usage_reused"] = True
    else:
        details = extract_with_claude(normalized_text, broker, require_runs=False)
        st.session_state["parsed_details"] = {"text": normalized_text, "model": model, "broker": broker, "details": details}
    if want_image and broker == "HDFC" and details.get("total_runs") is None:
        raise CreativeError("Please include the total runs to generate an HDFC image.")
    result = {
        "image": None,
        "caption": build_whatsapp_caption(details, broker) if want_caption else None,
        "details": details,
        "contest": CONTESTS[broker],
        "broker": broker,
        "unsupported_fields": [],
    }
    if not want_image:
        return result
    with tempfile.TemporaryDirectory(prefix="rm-creative-") as temp_name:
        temp_dir = Path(temp_name)
        photo_path = temp_dir / f"portrait{suffix}"
        output_path = temp_dir / "creative.png"
        photo_path.write_bytes(photo_bytes)
        portrait_cache = temp_dir / "cutout.png"
        previous = st.session_state.get("result", {})
        if previous.get("source_photo") == photo_bytes and previous.get("cutout"):
            portrait_cache.write_bytes(previous["cutout"])
            portrait_cache.with_suffix(".json").write_text(previous["cutout_metadata"])
        summary = render_creative(photo_path, details, output_path, framing, portrait_cache, broker)
        result.update({
            "image": output_path.read_bytes(),
            "details": details,
            "slab": summary.get("slab"),
            "gradient": summary.get("gradient"),
            "unsupported_fields": summary.get("unsupported_fields", []),
            "source_photo": photo_bytes,
            "source_suffix": suffix,
            "cutout": portrait_cache.read_bytes(),
            "cutout_metadata": portrait_cache.with_suffix(".json").read_text(),
        })
    return result


st.set_page_config(page_title="RM Creative Generator", page_icon="🏆", layout="centered")

st.title("RM Creative Generator")
broker = st.selectbox("Choose broker", ["HDFC", "SMC"], key="selected_broker")
def track_usage(**fields):
    try:
        return record_event(st.session_state,
            secret("USAGE_WEBHOOK_URL") or os.environ.get("USAGE_WEBHOOK_URL", ""),
            secret("USAGE_WEBHOOK_SECRET") or os.environ.get("USAGE_WEBHOOK_SECRET", ""),
            broker=broker, **fields)
    except Exception as exc:
        # Tracking is optional, including during mixed-version deployments.
        # Keep exception text out of logs: it may contain configuration values.
        logging.getLogger(__name__).warning(
            "Usage tracking skipped (%s); upload matching streamlit_app.py and usage_tracking.py",
            type(exc).__name__,
        )
        return False

st.caption("Usage counts are logged privately when enabled. Photos and pasted details are not logged.")
operator = st.selectbox("Your name", (*OPERATOR_NAMES, "Write your name"), index=None,
                        placeholder="Select your name (optional)",
                        help="For private usage reporting only. Names are self-reported.")
if operator == "Write your name":
    operator = st.text_input("Write your name", key="usage_manual_operator", max_chars=80)
st.session_state["usage_operator"] = (operator or "").strip()
if not st.session_state.get("usage_visit_recorded"):
    track_usage(action="visit")
    st.session_state["usage_visit_recorded"] = True
st.header(CONTESTS[broker])
st.caption("Paste the details below. Add an RM photo only if you want an image.")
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

st.write("Outputs")
output_options = st.columns(2)
want_image = output_options[0].checkbox("Generate image", value=True, key="want_image")
want_caption = output_options[1].checkbox("Generate caption", value=True, key="want_caption")

with st.form(f"creative_form_{broker}"):
    photo = st.file_uploader("RM photo", type=["jpg", "jpeg", "png", "webp"], disabled=not want_image, help="Required only when Generate image is selected.")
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
    submitted = st.form_submit_button("Generate selected outputs", type="primary", use_container_width=True)

if submitted:
    st.session_state["last_claude_usage"] = None
    st.session_state["last_usage_reused"] = False
    usage_started = time.monotonic()
    usage_status, usage_error = "failure", "validation"
    usage_images = usage_captions = 0
    if not want_image and not want_caption:
        st.error("Select at least one output: image or caption.")
    elif want_image and photo is None:
        st.error("Please upload an RM photograph.")
    elif len(details_text.strip()) < 3:
        st.error("Please enter the RM name and creative details.")
    else:
        photo_bytes = photo.getvalue() if want_image and photo is not None else None
        suffix = Path(photo.name).suffix.lower() if photo_bytes else ".png"
        if want_image and suffix not in ALLOWED_SUFFIXES:
            st.error("Upload a JPG, PNG, or WEBP photograph.")
        elif want_image and len(photo_bytes) > MAX_UPLOAD_BYTES:
            st.error("The photograph must be smaller than 12 MB.")
        else:
            try:
                with st.spinner("Generating your selected outputs…"):
                    st.session_state["result"] = generate(photo_bytes, suffix, details_text, framing, broker, want_image, want_caption)
                    usage_status, usage_error = "success", ""
                    usage_images = int(bool(st.session_state["result"].get("image")))
                    usage_captions = int(bool(st.session_state["result"].get("caption")))
            except CreativeError as exc:
                usage_error = "generation_error"
                st.error(str(exc))
            except Exception as exc:
                usage_error = "unexpected_error"
                st.error(f"Unexpected error: {exc}")
    attempt_usage = st.session_state["last_claude_usage"] or {}
    if st.session_state["last_usage_reused"] or usage_error == "validation":
        attempt_usage = {"input": 0, "output": 0, "cost": 0}
    output_mode = {(True, True): "Image + caption", (True, False): "Image only",
                   (False, True): "Caption only", (False, False): "No output selected"}
    track_usage(status=usage_status, images=usage_images, captions=usage_captions,
                output_mode=output_mode[(want_image, want_caption)],
                input_tokens=attempt_usage.get("input"), output_tokens=attempt_usage.get("output"),
                cost_inr=attempt_usage.get("cost"), error_code=usage_error,
                duration_ms=(time.monotonic() - usage_started) * 1000)

result = st.session_state.get("result")
if result and want_image and result.get("image"):
    preview = st.empty()
    with st.expander("Adjust photo", expanded=False):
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
    filename = (f"hdfc-year-end-bonanza-{safe_name}-{result['details']['total_runs']}-runs.png"
                if broker == "HDFC" else f"smc-rain-of-rewards-{safe_name}.png")
    share_component = register_component(
        "share_creative", html='<button type="button">Share Image</button><p role="status"></p>',
        css="""button { width:100%; min-height:48px; font:600 1rem system-ui; cursor:pointer;
          border-radius:0.5rem; border:1px solid #0F766E; color:#FFFFFF;
          background:#0F766E; padding:0.5rem 1rem; }
          button:hover:not(:disabled) { background:#115E59; }
          button:active:not(:disabled) { background:#134E4A; }
          button:focus-visible { outline:2px solid #FFFFFF; outline-offset:-5px; }
          button:disabled { opacity:0.7; cursor:wait; } p { margin:0.35rem 0; font:0.875rem system-ui; }
          p:empty { display:none; }""", js=(APP_DIR / "share_image.js").read_text(encoding="utf-8"),
    )
    share_component(data={"png": base64.b64encode(result["image"]).decode("ascii"),
                          "filename": filename, "caption": result.get("caption") if want_caption else None},
                    key="share_creative")
    st.download_button(
        "Download PNG",
        data=result["image"],
        file_name=filename,
        mime="image/png",
        type="primary",
        use_container_width=True,
    )
if result and want_caption and result.get("caption"):
    st.subheader("WhatsApp caption")
    render_copy_caption(result["caption"])
    st.code(result["caption"], language=None, wrap_lines=True)
if result and want_image and result.get("unsupported_fields"):
    message = "These supplied fields have no place on the image template"
    if result.get("caption") and want_caption:
        message += " but are included in the caption"
    st.info(message + ": " + ", ".join(result["unsupported_fields"]))

if "last_claude_usage" in st.session_state:
    with st.expander("Claude usage · latest attempt", expanded=False):
        usage = st.session_state["last_claude_usage"]
        if usage is not None:
            st.write(f"{usage['input'] + usage['output']:,} tokens ({usage['input']:,} input · {usage['output']:,} output)")
            if usage["cost"] is not None:
                st.write(f"Estimated cost: ₹{usage['cost']:.4f}")
                st.caption(f"Using ₹{usage['rate']:g} per USD; excludes taxes and billing adjustments.")
            else:
                st.caption("Cost estimate unavailable for this model, request or exchange-rate setting.")
        elif st.session_state.get("last_usage_reused"):
            st.write("Reused details: 0 new tokens · ₹0.00")
        else:
            st.caption("No token usage was reported for this attempt.")
