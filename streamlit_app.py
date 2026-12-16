#!/usr/bin/env python3
"""Streamlit Community Cloud entrypoint for the RM Creative Generator."""

from __future__ import annotations

import base64
import json
import logging
import os
import random
import re
import tempfile
import time
from pathlib import Path
from typing import Any

import streamlit as st
from streamlit.components.v1 import html as component_html
from streamlit.components.v2 import component as register_component
from usage_tracking import record_event
from claude_usage import summarize_usage
from clipboard_photo import decode_clipboard_photo
from bgclear_cutout import UnusableBgclearCutout, remove_background as bgclear_remove_background
from cloudinary_cutout import remove_background as cloudinary_remove_background
from creative_core import (
    ALLOWED_SUFFIXES, APP_DIR, CAPTION_VARIATIONS, CONTESTS, MAX_UPLOAD_BYTES, CreativeError,
    build_whatsapp_caption, extract_with_claude as extract_details, extract_with_freeai, render_creative,
)


OPERATOR_NAMES = ("Anuj", "Arya", "Deepak", "Manasi", "Manoj", "Mansi", "Praful", "Rica", "Thejus", "Twinkle")
DEFAULT_CLAUDE_MODEL = "claude-haiku-5-5"
CLAUDE_MODELS = {
    DEFAULT_CLAUDE_MODEL: "Claude Haiku 5.5",
    "claude-sonnet-5-5": "Claude Sonnet 5.5",
}
FREEAI_MODEL = "freeai_auto"
MODEL_LABELS = {**CLAUDE_MODELS, FREEAI_MODEL: "FreeAI (experimental)"}

def secret(name: str, default: str = "") -> str:
    try:
        value = st.secrets.get(name, default)
    except FileNotFoundError:
        value = default
    return str(value).strip()


def cloudinary_credentials() -> tuple[str, str, str]:
    def setting(name: str) -> str:
        return secret(name) or os.environ.get(name, "").strip()

    return setting("CLOUDINARY_CLOUD_NAME"), setting("CLOUDINARY_API_KEY"), setting("CLOUDINARY_API_SECRET")


def bgclear_key() -> str:
    return secret("BGCLEAR_API_KEY") or os.environ.get("BGCLEAR_API_KEY", "").strip()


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


def extract_with_claude(details_text: str, broker: str = "HDFC", require_runs: bool = True, *,
                        model: str = DEFAULT_CLAUDE_MODEL) -> dict[str, Any]:
    def store_usage(model, usage):
        st.session_state["last_claude_usage"] = summarize_usage(
            model, usage, secret("USD_INR_RATE", "93")
        )

    return extract_details(
        details_text, broker, require_runs,
        api_key=secret("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_API_KEY", "").strip(),
        model=model,
        on_usage=store_usage,
    )


def generate(photo_bytes: bytes | None, suffix: str, details_text: str, framing: dict[str, float] | None = None, broker: str = "HDFC", want_image: bool = True, want_caption: bool = True, *, model: str = DEFAULT_CLAUDE_MODEL, background_engine: str = "standard") -> dict[str, Any]:
    if not want_image and not want_caption:
        raise CreativeError("Select at least one output: image or caption.")
    if want_image and not photo_bytes:
        raise CreativeError("Please upload an RM photograph to generate an image.")
    normalized_text = details_text.strip()
    cached = st.session_state.get("parsed_details", {})
    if cached.get("text") == normalized_text and cached.get("model") == model and cached.get("broker") == broker:
        details = cached["details"]
        st.session_state["last_usage_reused"] = True
    else:
        if model == "freeai_auto":
            details = extract_with_freeai(
                normalized_text, broker, False,
                api_key=secret("FREEAI_API_KEY") or os.environ.get("FREEAI_API_KEY", "").strip(),
            )
        else:
            details = extract_with_claude(normalized_text, broker, require_runs=False, model=model)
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
        actual_engine = background_engine
        fallback_notice = None
        previous = st.session_state.get("result", {})
        reuse = (previous.get("source_photo") == photo_bytes and previous.get("cutout")
                 and previous.get("background_engine", "standard") == background_engine)
        if reuse:
            portrait_cache.write_bytes(previous["cutout"])
            portrait_cache.with_suffix(".json").write_text(previous["cutout_metadata"])
        if background_engine in ("cloudinary", "bgclear"):
            cutout_input = temp_dir / "external-cutout.png"
            try:
                if reuse:
                    cutout_input.write_bytes(previous["cutout"])
                elif background_engine == "cloudinary":
                    cloudinary_remove_background(photo_path, cutout_input, cloudinary_credentials())
                else:
                    bgclear_remove_background(photo_path, cutout_input, bgclear_key())
                summary = render_creative(cutout_input, details, output_path, framing, portrait_cache, broker, pre_cut=True)
            except CreativeError as exc:
                if background_engine != "bgclear" or not (
                    isinstance(exc, UnusableBgclearCutout)
                    or str(exc).removeprefix("error: ").startswith(
                        ("No visible subject in the photo frame", "background removal could not detect a person")
                    )
                ):
                    raise
                # Use a new cache path so the Standard retry cannot reuse the bad cutout.
                portrait_cache = temp_dir / "standard-cutout.png"
                summary = render_creative(photo_path, details, output_path, None, portrait_cache, broker)
                actual_engine = "standard"
                fallback_notice = "bgclear produced no usable portrait in the frame. Standard was used with automatic framing."
        else:
            summary = render_creative(photo_path, details, output_path, framing, portrait_cache, broker)
        result.update({
            "image": output_path.read_bytes(),
            "details": details,
            "slab": summary.get("slab"),
            "gradient": summary.get("gradient"),
            "unsupported_fields": summary.get("unsupported_fields", []),
            "source_photo": photo_bytes,
            "source_suffix": suffix,
            "background_engine": actual_engine,
            "background_fallback_notice": fallback_notice,
            "cutout": portrait_cache.read_bytes(),
            "cutout_metadata": portrait_cache.with_suffix(".json").read_text(),
        })
    return result


st.set_page_config(page_title="RM Creative Generator", page_icon="🏆", layout="centered")

st.html("""
<style>
  [data-testid="stMainBlockContainer"] {
    max-width: 55rem;
    padding-top: clamp(3.25rem, 8vw, 5rem);
    padding-bottom: 3rem;
  }
  .studio-intro {
    padding: 0 0 1.25rem;
    border-bottom: 1px solid color-mix(in srgb, currentColor 18%, transparent);
    margin-bottom: .5rem;
  }
  .studio-intro h1 {
    font-size: clamp(1.95rem, 5vw, 3rem);
    line-height: 1.08;
    letter-spacing: -.045em;
    margin: .35rem 0 .65rem;
    padding: 0;
  }
  .studio-intro p { margin: 0; max-width: 38rem; }
  .studio-kicker {
    display: block; font-size: .75rem; font-weight: 750;
    letter-spacing: .1em; text-transform: uppercase;
  }
  .studio-kicker::before {
    content: ""; display: inline-block; width: 1.25em; height: .2em;
    margin-right: .65em; vertical-align: .24em; background: #D89521;
  }
  .st-key-campaign_controls, .st-key-output_controls, .st-key-pasted_photo_ready {
    background: color-mix(in srgb, currentColor 4%, transparent);
    padding: clamp(.75rem, 2.5vw, 1.25rem);
    border: 1px solid color-mix(in srgb, currentColor 15%, transparent);
    border-radius: .8rem;
  }
  .st-key-campaign_controls button { min-height: 2.5rem; }
  .studio-step { margin: .75rem 0 .1rem; }
  .studio-step h2 { margin: .25rem 0 0; padding: 0; font-size: clamp(1.45rem, 3vw, 1.85rem); letter-spacing: -.025em; }
  .st-key-generate_outputs button, .st-key-download_creative button { min-height: 3rem; }
  .studio-footer { margin-top: .75rem; }
</style>
<header class="studio-intro">
  <span class="studio-kicker">Basket Investing</span>
  <h1>RM Creative Generator</h1>
  <p>Create a campaign image and a ready-to-copy WhatsApp caption.</p>
</header>
""")


def section_heading(step: str, label: str) -> None:
    st.html(f'<div class="studio-step"><span class="studio-kicker">Step {step}</span><h2>{label}</h2></div>')


def start_fresh() -> None:
    state = st.session_state
    draft = state.get("creative_draft", 0)
    for key in (
        "result", "parsed_details", "pasted_portrait",
        "background_engine_choice",
        "last_claude_usage", "last_claude_model", "last_usage_reused",
        f"portrait_clipboard_{draft}", f"portrait_upload_{draft}",
        *(f"creative_details_{broker}_{draft}" for broker in CONTESTS),
    ):
        state.pop(key, None)
    # New widget identities discard old browser-side uploads and clipboard events.
    state["creative_draft"] = draft + 1
    reset_photo_framing()


def randomize_caption() -> None:
    result = st.session_state.get("result")
    if result and result.get("caption"):
        current = result.get("caption_variant")
        result["caption_variant"] = random.choice(
            [i for i in range(len(CAPTION_VARIATIONS)) if i != current]
        )


def restore_standard_caption() -> None:
    result = st.session_state.get("result")
    if result:
        result.pop("caption_variant", None)


def reset_photo_framing() -> None:
    st.session_state["portrait_zoom"] = 1.0
    st.session_state["portrait_x"] = 0
    st.session_state["portrait_y"] = 0


def keep_broker_selected():
    selected = st.session_state["selected_broker"]
    if selected is None:
        st.session_state["selected_broker"] = st.session_state.get("last_selected_broker", "HDFC")
    else:
        st.session_state["last_selected_broker"] = selected


st.button("Start fresh", key="start_fresh_top", on_click=start_fresh,
          help="Clear the current photo, details, and outputs. Keep your selections.")
draft = st.session_state.get("creative_draft", 0)
section_heading("01", "Choose a campaign")
with st.container(key="campaign_controls"):
    broker = st.segmented_control("Broker", ["HDFC", "SMC"], default="HDFC",
                                  key="selected_broker", on_change=keep_broker_selected)
    st.subheader(CONTESTS[broker])
    operator = st.pills("Your name (optional)", (*OPERATOR_NAMES, "Write your name"),
                        key="selected_operator", help="For private usage reporting only. Names are self-reported.")
    if operator == "Write your name":
        operator = st.text_input("Write your name", key="usage_manual_operator", max_chars=80)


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

st.session_state["usage_operator"] = (operator or "").strip()
if not st.session_state.get("usage_visit_recorded"):
    track_usage(action="visit")
    st.session_state["usage_visit_recorded"] = True
if st.session_state.get("result", {}).get("broker", "HDFC") != broker:
    st.session_state.pop("result", None)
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

section_heading("02", "Build your creative")
with st.container(key="output_controls"):
    st.markdown("**What do you want to generate?**")
    output_options = st.columns(2)
    want_image = output_options[0].checkbox("Generate image", value=True, key="want_image")
    want_caption = output_options[1].checkbox("Generate caption", value=True, key="want_caption")
    st.caption("A photo is only needed when generating an image.")

freeai_ready = bool(secret("FREEAI_API_KEY") or os.environ.get("FREEAI_API_KEY", "").strip())
selected_model = st.radio(
    "AI Model", (*CLAUDE_MODELS, FREEAI_MODEL) if freeai_ready else tuple(CLAUDE_MODELS),
    index=0, format_func=MODEL_LABELS.__getitem__, horizontal=True, key="creative_text_model",
    help="Reads the pasted details. Does not affect photo processing.",
)
if selected_model == FREEAI_MODEL:
    st.caption("FreeAI sends the pasted text to an external provider. Use only dummy or organization-approved details.")

photo = None
pasted_photo = None
background_engine = "standard"
if want_image:
    cloudinary_ready = all(cloudinary_credentials())
    bgclear_ready = bool(bgclear_key())
    engine_options = ("standard",) + (("cloudinary",) if cloudinary_ready else ()) + (("bgclear",) if bgclear_ready else ())
    background_engine = st.radio(
        "Background Removal Engine", engine_options,
        index=0,
        format_func={"cloudinary": "Cloudinary API (refined)", "standard": "Standard",
                     "bgclear": "bgclear API (free preview)"}.__getitem__,
        horizontal=True, key="background_engine_choice",
    )
    if background_engine == "cloudinary":
        st.caption("Cloudinary sends the photo to an external service and uses account credits. Choose Standard for photos not approved for external processing.")
    elif background_engine == "bgclear":
        st.caption("bgclear sends the photo to an external service. The cutout is limited to 800 px on its longest side and uses no credits. Use only approved photos.")
    else:
        missing_engines = [name for name, ready in (("Cloudinary", cloudinary_ready), ("bgclear", bgclear_ready)) if not ready]
        if missing_engines:
            st.caption("An admin can enable " + " and ".join(missing_engines) + " in Streamlit Secrets.")
    source = st.segmented_control("Photo source", ["Upload photo", "Paste photo"], default="Upload photo")
    if source == "Paste photo":
        paste_component = register_component(
            "paste_portrait",
            html='<div class="paste-box"><label for="photo-clipboard">Paste a photo</label>'
                 '<textarea id="photo-clipboard" rows="1" placeholder="Click here and press ⌘V or Ctrl+V" inputmode="none" aria-describedby="paste-hint"></textarea>'
                 '<small id="paste-hint">JPG, PNG or WEBP · up to 12 MB</small>'
                 '<div role="status" aria-live="polite"></div></div>',
            css=""".paste-box { padding:0.85rem; border-radius:0.65rem;
              background:var(--st-secondary-background-color); color:var(--st-text-color); }
            label { display:block; font-weight:600; }
            textarea { display:block; width:100%; box-sizing:border-box; margin:0.4rem 0;
              padding:0.65rem; min-height:44px; resize:none; font:inherit; border-radius:0.5rem;
              border:1px dashed var(--st-text-color); background:var(--st-background-color); color:inherit; }
            textarea:hover { border-style:solid; }
            textarea:focus-visible { outline:2px solid var(--st-text-color); outline-offset:2px; }
            textarea::placeholder { color:inherit; opacity:1; }
            [role=status] { margin-top:0.35rem; }
            [role=status]:empty { display:none; }
            .paste-box[data-reading=true] textarea { animation:paste-read 900ms ease-in-out infinite alternate; }
            @keyframes paste-read { to { opacity:0.65; } }
            @media (prefers-reduced-motion: reduce) {
              .paste-box[data-reading=true] textarea { animation:none; }
            }""",
            js=(APP_DIR / "paste_photo.js").read_text(encoding="utf-8"),
        )
        pasted = paste_component(key=f"portrait_clipboard_{draft}", data={"maxBytes": MAX_UPLOAD_BYTES},
                                 on_photo_change=lambda: None)
        encoded_photo = getattr(pasted, "photo", None)
        if encoded_photo is not None:
            try:
                st.session_state["pasted_portrait"] = decode_clipboard_photo(encoded_photo)
            except ValueError as exc:
                st.session_state.pop("pasted_portrait", None)
                st.error(str(exc))
        if st.session_state.get("pasted_portrait"):
            with st.container(key="pasted_photo_ready"):
                preview_col, info_col = st.columns([1, 5], vertical_alignment="center")
                preview_col.image(st.session_state["pasted_portrait"][0], width=72)
                info_col.markdown("**✓ Photo ready**")
                info_col.caption("Paste another photo to replace it.")
                if st.button("Remove pasted photo", key="remove_pasted_portrait"):
                    st.session_state.pop("pasted_portrait", None)
                    st.rerun()
            pasted_photo = st.session_state["pasted_portrait"]
    else:
        photo = st.file_uploader("RM photo", type=["jpg", "jpeg", "png", "webp"],
                                 key=f"portrait_upload_{draft}",
                                 help="Choose a clear photo of the RM’s face and shoulders, up to 12 MB.")

if pasted_photo is not None:
    st.html("""<style>
      .st-key-pasted_photo_ready {
        border-inline-start: 3px solid #20A57A;
        animation:photo-ready 220ms ease-out both;
      }
      .st-key-generate_outputs button {
        background:#087652; border-color:#087652; color:#fff;
      }
      .st-key-generate_outputs button:hover { background:#065F46; }
      .st-key-generate_outputs button:focus-visible {
        outline:2px solid white; outline-offset:-4px;
      }
      @keyframes photo-ready { from { opacity:0.72; transform:translateY(4px); } }
      @media (prefers-reduced-motion: reduce) { .st-key-pasted_photo_ready { animation:none; } }
    </style>""")

with st.form(f"creative_form_{broker}_{draft}"):
    details_text = st.text_area(
        "RM and performance details",
        key=f"creative_details_{broker}_{draft}",
        height=190,
        help="Paste the details as you received them, or enter one field per line.",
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
    with st.container(key="generate_outputs"):
        generate_label = (
            "Generate image & caption" if want_image and want_caption
            else "Generate image" if want_image
            else "Generate caption" if want_caption
            else "Generate"
        )
        submitted = st.form_submit_button(
            generate_label, type="primary", use_container_width=True,
            disabled=not (want_image or want_caption),
        )

if submitted:
    st.session_state["last_claude_model"] = selected_model
    st.session_state["last_claude_usage"] = None
    st.session_state["last_usage_reused"] = False
    usage_started = time.monotonic()
    usage_status, usage_error = "failure", "validation"
    failure_reason = None
    usage_images = usage_captions = 0
    usage_details = None
    if not want_image and not want_caption:
        failure_reason = "no_output"
        st.error("Select at least one output: image or caption.")
    elif want_image and photo is None and pasted_photo is None:
        failure_reason = "missing_photo"
        st.error("Please upload or paste an RM photograph.")
    elif len(details_text.strip()) < 3:
        failure_reason = "missing_details"
        st.error("Please enter the RM name and creative details.")
    else:
        photo_bytes = photo.getvalue() if want_image and photo is not None else None
        suffix = Path(photo.name).suffix.lower() if photo_bytes else ".png"
        if pasted_photo is not None:
            photo_bytes, suffix = pasted_photo
        if want_image and suffix not in ALLOWED_SUFFIXES:
            failure_reason = "photo_format"
            st.error("Upload a JPG, PNG, or WEBP photograph.")
        elif want_image and (not photo_bytes or len(photo_bytes) > MAX_UPLOAD_BYTES):
            failure_reason = "photo_size"
            st.error("Choose a non-empty photograph that is 12 MB or smaller.")
        else:
            try:
                with st.spinner("Generating your selected outputs…"):
                    st.session_state["result"] = generate(
                        photo_bytes, suffix, details_text, framing, broker, want_image, want_caption,
                        model=selected_model, background_engine=background_engine,
                    )
                    usage_status, usage_error = "success", ""
                    usage_images = int(bool(st.session_state["result"].get("image")))
                    usage_captions = int(bool(st.session_state["result"].get("caption")))
            except CreativeError as exc:
                usage_error = "generation_error"
                st.error(str(exc))
            except Exception as exc:
                usage_error = "unexpected_error"
                st.error(f"Unexpected error: {exc}")
            parsed = st.session_state.get("parsed_details", {})
            if (parsed.get("text") == details_text.strip() and parsed.get("model") == selected_model
                    and parsed.get("broker") == broker):
                usage_details = parsed.get("details")
            if usage_status == "failure":
                failure_reason = (
                    "details_extraction" if usage_details is None else
                    "missing_runs" if want_image and broker == "HDFC" and usage_details.get("total_runs") is None else
                    "image_generation" if want_image else "unexpected"
                )
    attempt_usage = st.session_state["last_claude_usage"] or {}
    if st.session_state["last_usage_reused"] or usage_error == "validation":
        attempt_usage = {"input": 0, "output": 0, "cost": 0}
    elif selected_model == FREEAI_MODEL:
        attempt_usage = {"cost": 0}  # No Claude call for this route.
    output_mode = {(True, True): "Image + caption", (True, False): "Image only",
                   (False, True): "Caption only", (False, False): "No output selected"}
    track_usage(status=usage_status, images=usage_images, captions=usage_captions,
                failure_reason=failure_reason,
                creative_details=usage_details,
                output_mode=output_mode[(want_image, want_caption)],
                input_tokens=attempt_usage.get("input"), output_tokens=attempt_usage.get("output"),
                cost_inr=attempt_usage.get("cost"), error_code=usage_error,
                duration_ms=(time.monotonic() - usage_started) * 1000)

result = st.session_state.get("result")
caption = result.get("caption") if result and want_caption else None
caption_variant = result.get("caption_variant") if caption else None
if caption_variant is not None:
    caption = build_whatsapp_caption(result["details"], result["broker"], variant=caption_variant)
show_results = result and ((want_image and result.get("image")) or caption)
if show_results:
    section_heading("03", "Your results")
if result and want_image and result.get("image"):
    st.subheader("Campaign image")
    if result.get("background_fallback_notice"):
        st.warning(result["background_fallback_notice"])
    if result.get("background_engine") == "cloudinary":
        st.caption("Background removed with Cloudinary")
    elif result.get("background_engine") == "bgclear":
        st.caption("Background removed with bgclear (free preview)")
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
                if result.get("background_engine") in ("cloudinary", "bgclear"):
                    summary = render_creative(
                        portrait_cache, result["details"], output_path, framing, portrait_cache, broker, pre_cut=True,
                    )
                else:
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
        "share_creative", html='<div class="image-actions"><button type="button" id="share-image">Share Image</button>'
                               '<button type="button" id="copy-image">Copy Image</button></div><p role="status"></p>',
        css=""".image-actions { display:flex; flex-wrap:wrap; gap:0.5rem; }
          button { flex:1 1 14rem; min-height:48px; font:600 1rem system-ui; cursor:pointer;
          border-radius:0.5rem; border:1px solid #0F766E; color:#FFFFFF;
          background:#0F766E; padding:0.5rem 1rem; }
          button:hover:not(:disabled) { background:#115E59; }
          button:active:not(:disabled) { background:#134E4A; }
          button:focus-visible { outline:2px solid #FFFFFF; outline-offset:-5px; }
          #copy-image { color:var(--st-text-color); background:var(--st-secondary-background-color);
            border-color:var(--st-text-color); }
          #copy-image:hover:not(:disabled), #copy-image:focus-visible { outline:2px solid var(--st-text-color); outline-offset:-4px; }
          #copy-image:active:not(:disabled) { outline-width:3px; }
          button:disabled { opacity:0.7; cursor:wait; } p { margin:0.35rem 0; font:0.875rem system-ui; }
          p:empty { display:none; }""", js=(APP_DIR / "share_image.js").read_text(encoding="utf-8"),
    )
    share_component(data={"png": base64.b64encode(result["image"]).decode("ascii"),
                          "filename": filename, "caption": caption},
                    key="share_creative")
    with st.container(key="download_creative"):
        st.download_button(
            "Download PNG",
            data=result["image"],
            file_name=filename,
            mime="image/png",
            use_container_width=True,
        )
if caption:
    st.subheader("WhatsApp caption")
    st.caption("Standard caption" if caption_variant is None else f"Variation {caption_variant + 1} of {len(CAPTION_VARIATIONS)}")
    caption_actions = st.columns(2)
    caption_actions[0].button("Randomize", key="randomize_caption", on_click=randomize_caption,
                              help="Try another caption without changing the details or hashtags.",
                              use_container_width=True)
    if caption_variant is not None:
        caption_actions[1].button("Use standard caption", key="restore_caption", on_click=restore_standard_caption,
                                  use_container_width=True)
    render_copy_caption(caption)
    st.code(caption, language=None, wrap_lines=True)
if result and want_image and result.get("unsupported_fields"):
    message = "These supplied fields have no place on the image template"
    if result.get("caption") and want_caption:
        message += " but are included in the caption"
    st.info(message + ": " + ", ".join(result["unsupported_fields"]))

if show_results:
    st.button("Start fresh", key="start_fresh_results", on_click=start_fresh,
              help="Clear the current photo, details, and outputs. Keep your selections.")

with st.container(key="studio_footer"):
    st.html('<hr class="studio-footer">')
    st.caption("When tracking is enabled, submitted creative details and usage are saved to the private team Sheet. Photos and raw pasted text are not saved there.")

if "last_claude_usage" in st.session_state:
    with st.expander("Claude usage · latest attempt", expanded=False):
        last_model = st.session_state.get("last_claude_model")
        if last_model in MODEL_LABELS:
            st.caption(MODEL_LABELS[last_model])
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
        elif last_model == FREEAI_MODEL:
            st.caption("No Claude call was made.")
        else:
            st.caption("No token usage was reported for this attempt.")
