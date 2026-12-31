#!/usr/bin/env python3
"""Streamlit Community Cloud entrypoint for the RM Creative Generator."""

from __future__ import annotations

import base64
from contextlib import contextmanager
import json
import logging
import os
import random
import re
import tempfile
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import streamlit as st
from streamlit.components.v1 import html as component_html
from streamlit.components.v2 import component as register_component
from usage_tracking import record_event
from claude_usage import summarize_usage
from clipboard_photo import decode_clipboard_photo
from bgclear_cutout import UnusableBgclearCutout, remove_background as bgclear_remove_background
from cloudinary_cutout import remove_background as cloudinary_remove_background
from creative_core import (
    ALLOWED_SUFFIXES, APP_DIR, CAPTION_VARIATIONS, CONTESTS, HDFC_SLABS, MAX_UPLOAD_BYTES, CreativeError,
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
        background:#1559be; color:white; font-size:17px; font-weight:650; cursor:pointer;
        display:flex; align-items:center; justify-content:center; gap:10px; }
      button:hover { background:#104caa; }
      button:focus-visible { outline:3px solid white; outline-offset:-5px; }
      button.copied { background:#186347; }
      #status { margin:8px 0 0; font-size:13px; line-height:18px; color:#135099; }
      @media (prefers-color-scheme: dark) { #status { color:#a8ceff; } }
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


def read_details(details_text, broker, model):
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
    return details


def generate(photo_bytes: bytes | None, suffix: str, details_text: str, framing: dict[str, float] | None = None, broker: str = "HDFC", want_image: bool = True, want_caption: bool = True, *, model: str = DEFAULT_CLAUDE_MODEL, background_engine: str = "standard", reviewed_details: dict | None = None, progress=None, slab: str | None = None, fee_shield: bool = False) -> dict[str, Any]:
    if not want_image and not want_caption:
        raise CreativeError("Select at least one output: image or caption.")
    if progress:
        progress(10, "Checking entered details" if reviewed_details is not None else "Reading pasted details")
    details = reviewed_details if reviewed_details is not None else (
        read_details(details_text, broker, model) if details_text.strip() else {}
    )
    layout_choice = {"slab": slab} if broker == "HDFC" and details.get("total_runs") is None and slab else {}
    if broker == "HDFC" and fee_shield:
        layout_choice["fee_shield"] = True
    if progress:
        progress(30, "Preparing selected outputs")
    result = {
        "image": None,
        "caption": build_whatsapp_caption(details, broker) if want_caption else None,
        "details": details,
        "contest": CONTESTS[broker],
        "broker": broker,
        "unsupported_fields": [],
        "fee_shield": False,
    }
    if not want_image:
        return result
    with tempfile.TemporaryDirectory(prefix="rm-creative-") as temp_name:
        temp_dir = Path(temp_name)
        photo_path = temp_dir / f"portrait{suffix}"
        output_path = temp_dir / "creative.png"
        if photo_bytes is None:
            if progress:
                progress(50, "Rendering without a portrait")
            summary = render_creative(None, details, output_path, broker=broker, **layout_choice)
            if progress:
                progress(90, "Preparing the PNG for download")
            result.update(image=output_path.read_bytes(), slab=summary.get("slab"),
                          fee_shield=summary.get("fee_shield", False),
                          unsupported_fields=summary.get("unsupported_fields", []))
            return result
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
        if progress:
            progress(50, "Reusing the portrait and rendering" if reuse else "Processing the portrait and rendering")
        if background_engine in ("cloudinary", "bgclear"):
            cutout_input = temp_dir / "external-cutout.png"
            try:
                if reuse:
                    cutout_input.write_bytes(previous["cutout"])
                elif background_engine == "cloudinary":
                    cloudinary_remove_background(photo_path, cutout_input, cloudinary_credentials())
                else:
                    bgclear_remove_background(photo_path, cutout_input, bgclear_key())
                summary = render_creative(cutout_input, details, output_path, framing, portrait_cache, broker, pre_cut=True, **layout_choice)
            except CreativeError as exc:
                retry_standard = background_engine == "cloudinary" or (
                    background_engine == "bgclear" and (
                        isinstance(exc, UnusableBgclearCutout)
                        or str(exc).removeprefix("error: ").startswith(
                            ("No visible subject in the photo frame", "background removal could not detect a person")
                        )
                    )
                )
                if not retry_standard:
                    raise
                # Use a new cache path so the Standard retry cannot reuse the bad cutout.
                portrait_cache = temp_dir / "standard-cutout.png"
                if progress:
                    progress(65, "Retrying the portrait with Standard")
                try:
                    summary = render_creative(photo_path, details, output_path, None, portrait_cache, broker, **layout_choice)
                except CreativeError as fallback_error:
                    provider = "Cloudinary" if background_engine == "cloudinary" else "bgclear"
                    raise CreativeError(f"{provider} couldn’t create the image, and the Standard retry failed: {fallback_error}") from None
                actual_engine = "standard"
                provider = "Cloudinary" if background_engine == "cloudinary" else "bgclear"
                fallback_notice = f"{provider} couldn’t create the image. Standard was used automatically."
        else:
            summary = render_creative(photo_path, details, output_path, framing, portrait_cache, broker, **layout_choice)
        if progress:
            progress(90, "Preparing the PNG for download")
        result.update({
            "image": output_path.read_bytes(),
            "details": details,
            "slab": summary.get("slab"),
            "fee_shield": summary.get("fee_shield", False),
            "gradient": summary.get("gradient"),
            "unsupported_fields": summary.get("unsupported_fields", []),
            "source_photo": photo_bytes,
            "source_suffix": suffix,
            "background_engine": actual_engine,
            "background_fallback_notice": fallback_notice,
            "applied_framing": {} if fallback_notice else (framing or {}),
            "cutout": portrait_cache.read_bytes(),
            "cutout_metadata": portrait_cache.with_suffix(".json").read_text(),
        })
    return result


st.set_page_config(page_title="RM Creative Generator", page_icon="🏆", layout="centered")

st.html("""
<style>
  [data-testid="stAppViewContainer"] {
    --studio-blue: #1766d5;
    background-image: radial-gradient(ellipse 42rem 24rem at 12% 3%, #418cff25, transparent),
                      radial-gradient(ellipse 36rem 28rem at 99% 27%, #59bfff17, transparent);
  }
  [data-testid="stMainBlockContainer"], [data-testid="stMainBlockContainer"] button,
  [data-testid="stMainBlockContainer"] input, [data-testid="stMainBlockContainer"] textarea {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
  }
  [data-testid="stMainBlockContainer"] {
    max-width: 55rem;
    padding-top: clamp(3.25rem, 8vw, 5rem);
    padding-bottom: 3rem;
  }
  .studio-intro {
    padding: 1.4rem 1.55rem;
    border: 1px solid color-mix(in srgb, currentColor 16%, transparent);
    border-radius: 1.6rem;
    background: linear-gradient(135deg, #488df42c, #73bfff09 72%);
    box-shadow: inset 0 1px 0 #ffffff35, 0 .75rem 2.5rem #071d4515;
    -webkit-backdrop-filter: blur(15px) saturate(130%);
    backdrop-filter: blur(15px) saturate(130%);
    margin-bottom: .5rem;
  }
  .studio-intro h1 {
    font-size: 2.65rem;
    line-height: 1.08;
    letter-spacing: -.037em;
    margin: .35rem 0 .65rem;
    padding: 0;
  }
  .studio-intro p { margin: 0; max-width: 38rem; text-wrap: pretty; }
  .studio-intro h1, .studio-step h2 { text-wrap: balance; }
  @media (max-width: 540px) {
    .studio-intro { padding: 1.15rem; }
    .studio-intro h1 { font-size: 1.95rem; }
  }
  .studio-kicker {
    display: block; font-size: .75rem; font-weight: 750;
    letter-spacing: .1em; text-transform: uppercase;
  }
  .studio-kicker::before {
    content: ""; display: inline-block; width: 1.25em; height: .2em;
    margin-right: .65em; vertical-align: .24em; background: #4e9afa;
  }
  .st-key-campaign_controls, .st-key-output_controls, .st-key-pasted_photo_ready, .st-key-creative_feedback {
    background: color-mix(in srgb, currentColor 4%, transparent);
    padding: clamp(.75rem, 2.5vw, 1.25rem);
    border: 1px solid color-mix(in srgb, currentColor 15%, transparent);
    border-radius: .8rem;
  }
  /* Use small translucent tints over the active Streamlit canvas. An opaque
     light fallback would wash out text when dark mode is picked in the app. */
  .st-key-campaign_controls, .st-key-output_controls {
    background: transparent;
    background: linear-gradient(128deg,
      color-mix(in srgb, #4d97ff 14%, transparent),
      color-mix(in srgb, currentColor 4%, transparent) 80%);
    border: 1px solid color-mix(in srgb, currentColor 18%, transparent);
    border-radius: 1.25rem;
    box-shadow: inset 0 1px 0 color-mix(in srgb, currentColor 12%, transparent),
                0 .4rem 1.35rem color-mix(in srgb, #061329 9%, transparent);
  }
  .st-key-campaign_controls [data-testid="stSegmentedControl"] button,
  .st-key-model_glass [role="radiogroup"] > label,
  .st-key-engine_glass [role="radiogroup"] > label {
    border-radius: 999px;
    border: 1px solid color-mix(in srgb, currentColor 24%, transparent);
    min-height: 2.75rem;
  }
  .st-key-model_glass [role="radiogroup"] > label,
  .st-key-engine_glass [role="radiogroup"] > label {
    background: transparent;
    background: color-mix(in srgb, currentColor 5%, transparent);
    margin: 0;
    padding: .35rem .8rem;
    box-shadow: inset 0 1px 0 color-mix(in srgb, currentColor 10%, transparent);
  }
  .st-key-model_glass [role="radiogroup"],
  .st-key-engine_glass [role="radiogroup"] { flex-wrap: wrap; gap: .45rem; }
  .st-key-model_glass label:has(input:checked),
  .st-key-engine_glass label:has(input:checked) {
    border-color: #4586de;
    background: color-mix(in srgb, #4d97ff 17%, transparent);
  }
  .st-key-model_glass label:has(input:focus-visible),
  .st-key-engine_glass label:has(input:focus-visible) {
    outline: 2px solid currentColor;
    outline-offset: 2px;
  }
  .st-key-review_input button,
  .st-key-download_creative button,
  .st-key-creative_feedback button {
    border-radius: 999px;
    box-shadow: inset 0 1px 0 color-mix(in srgb, white 35%, transparent);
  }
  .st-key-review_input button:not(:disabled) {
    color: #fff;
    border-color: #1559be;
    background: linear-gradient(180deg, #226ccc, #124ca9);
  }
  .st-key-review_input button:not(:disabled):hover {
    color: #fff;
    background: #124ca9;
  }
  .st-key-review_input button:focus-visible, .st-key-creative_feedback button:focus-visible {
    outline: 2px solid #4e9afa;
    outline-offset: 3px;
  }
  .st-key-creative_feedback { margin-top: .65rem; background: #498cf011; }
  .st-key-creative_feedback button { min-height: 2.75rem; }
  .st-key-review_input button:not(:disabled):active,
  .st-key-download_creative button:not(:disabled):active { transform: scale(.985); }
  @media (prefers-reduced-motion: reduce) {
    .st-key-review_input button:not(:disabled):active,
    .st-key-download_creative button:not(:disabled):active { transform: none; }
  }
  .st-key-campaign_controls button { min-height: 2.5rem; }
  .studio-step { margin: .75rem 0 .1rem; }
  .studio-step h2 { margin: .25rem 0 0; padding: 0; font-size: clamp(1.45rem, 3vw, 1.85rem); letter-spacing: -.025em; }
  .st-key-review_input button, .st-key-download_creative button { min-height: 3rem; }
  .studio-footer { margin-top: .75rem; }
  .studio-busy {
    display:flex; align-items:center; gap:.9rem; padding:.85rem 1rem;
    border-radius:.75rem; background:var(--secondary-background-color, rgba(128,128,128,.12));
    animation:studio-enter 180ms cubic-bezier(.23,1,.32,1) both;
  }
  .studio-orbit {
    flex:none; width:1.65rem; height:1.65rem; border-radius:50%;
    border:2px solid color-mix(in srgb, currentColor 20%, transparent);
    border-top-color:#4e9afa; border-right-color:#4e9afa;
    animation:studio-spin 850ms linear infinite;
  }
  .studio-busy small { display:block; }
  @keyframes studio-spin { to { transform:rotate(1turn); } }
  @keyframes studio-enter { from { opacity:.65; transform:translateY(3px); } }
  @media (prefers-reduced-motion: reduce) {
    .studio-intro, .studio-busy, .studio-orbit { animation:none; }
  }
</style>
<header class="studio-intro">
  <span class="studio-kicker">Basket Investing</span>
  <h1>RM Creative Generator</h1>
  <p>Create a campaign image and a ready-to-copy WhatsApp caption.</p>
</header>
""")


def section_heading(step: str, label: str) -> None:
    st.html(f'<div class="studio-step"><span class="studio-kicker">Step {step}</span><h2>{label}</h2></div>')


@contextmanager
def studio_busy(title: str, description: str):
    """Show status for actual work, with no artificial delay."""
    slot = st.empty()
    slot.html(f'<div class="studio-busy" role="status"><span class="studio-orbit" aria-hidden="true"></span>'
              f'<div><strong>{title}</strong><small>{description}</small></div></div>')
    try:
        yield
    finally:
        slot.empty()


def start_fresh() -> None:
    state = st.session_state
    draft = state.get("creative_draft", 0)
    for key in (
        "result", "parsed_details", "pasted_portrait", "edit_photo",
        "background_engine_choice", "details_entry_mode",
        "last_claude_usage", "last_claude_model", "last_usage_reused",
        f"portrait_clipboard_{draft}", f"portrait_upload_{draft}",
        *(f"creative_details_{broker}_{draft}" for broker in CONTESTS),
    ):
        state.pop(key, None)
    # New widget identities discard old browser-side uploads and clipboard events.
    state["creative_draft"] = draft + 1
    reset_result_framing()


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


def reset_result_framing() -> None:
    st.session_state.update(result_zoom=1.0, result_x=0, result_y=0)


def load_result_framing(framing: dict) -> None:
    st.session_state.update(result_zoom=framing.get("zoom", 1.0),
                            result_x=round(framing.get("x", 0.0) * 100),
                            result_y=round(framing.get("y", 0.0) * 100))


def nudge_result(key: str, step: int) -> None:
    st.session_state[key] = max(-150, min(150, st.session_state.get(key, 0) + step))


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
if st.session_state.get("result", {}).get("broker", broker) != broker:
    st.session_state.pop("result", None)
    st.session_state.pop("edit_photo", None)
    reset_result_framing()

section_heading("02", "Prepare your creative")
with st.container(key="output_controls"):
    st.markdown("**What do you want to generate?**")
    output_options = st.columns(2)
    want_image = output_options[0].checkbox("Generate image", value=True, key="want_image")
    want_caption = output_options[1].checkbox("Generate caption", value=True, key="want_caption")
    st.caption("The RM photo is optional. If omitted, the image uses the template’s empty portrait frame.")

photo = None
pasted_photo = None
background_engine = "standard"
if want_image:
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
        border-color: #20A57A;
        animation:photo-ready 220ms ease-out both;
      }
      @keyframes photo-ready { from { opacity:0.72; transform:translateY(4px); } }
      @media (prefers-reduced-motion: reduce) { .st-key-pasted_photo_ready { animation:none; } }
    </style>""")

def details_fields(values, key_prefix):
    labels = {
        "rm_name": "RM name", "bm": "BM", "ch": "CH", "rh": "RH", "total_runs": "Runs",
        "total_fees": "Fees", "branch": "Branch", "sh": "SH", "zh": "ZH", "am": "AM", "zm": "ZM",
        "ftd_runs": "FTD runs", "ftd_subscription": "FTD subscription", "reward_points": "Reward points",
    }
    primary = ("rm_name", "bm", "ch", "rh", "total_runs", "total_fees", "branch") if broker == "HDFC" else (
        "rm_name", "bm", "am", "zm", "branch", "total_fees")
    details = {}

    def enter(keys):
        columns = st.columns(2)
        for index, key in enumerate(keys):
            value = values.get(key)
            details[key] = columns[index % 2].text_input(
                labels[key], value="" if value is None else str(value), key=f"{key_prefix}_{key}",
            ).strip() or None

    enter(primary)
    with st.expander("Additional details"):
        enter([key for key in labels if key not in primary])
    raw_runs = details["total_runs"] or ""
    runs_valid = not raw_runs or bool(re.fullmatch(r"[0-9]+(?:,[0-9]+)*", raw_runs) and len(raw_runs.replace(",", "")) <= 15)
    details["total_runs"] = int(raw_runs.replace(",", "")) if raw_runs and runs_valid else None
    if not runs_valid:
        st.warning("Enter Runs as a non-negative whole number.")
    return details, runs_valid


def choose_slab(key, current=None):
    options = tuple(HDFC_SLABS)
    return st.selectbox("HDFC slab if Runs is blank", options,
                        index=options.index(current) if current in HDFC_SLABS else 0,
                        format_func=lambda name: f"{name} · {HDFC_SLABS[name]}",
                        help="If Runs is provided, it takes precedence. Choosing a slab does not add a Runs value.",
                        key=key)


input_slab = None
fee_shield = False
with st.expander("RM and performance details", expanded=True):
    entry_mode = st.radio("How would you like to provide the details?", ("Paste details", "Enter fields manually"),
                          horizontal=True, key="details_entry_mode")
    manual_mode = entry_mode == "Enter fields manually"
    manual_details = None
    manual_valid = True
    details_text = ""
    st.caption("All details are optional. Fill in only what you have.")
    if manual_mode:
        st.caption("Manual entry skips AI text extraction.")
        manual_details, manual_valid = details_fields({}, f"manual_{broker}_{draft}")
    else:
        details_text = st.text_area(
        "Paste RM details",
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
    if want_image and broker == "HDFC" and (not manual_mode or manual_details["total_runs"] is None):
        input_slab = choose_slab(f"input_slab_{draft}")
    if want_image and broker == "HDFC":
        fee_shield = st.checkbox("Use the Slab 1 shield design", key=f"fee_shield_{draft}",
                                 help="On Slab 1 only, show the shield and gold fees instead of the Runs scorecard. Mid and Highest Slab keep their original artwork.")
selected_model = None
if want_image or not manual_mode:
    with st.expander("Advanced settings · AI model and background removal", expanded=False):
        if not manual_mode:
            freeai_ready = bool(secret("FREEAI_API_KEY") or os.environ.get("FREEAI_API_KEY", "").strip())
            with st.container(key="model_glass"):
                selected_model = st.radio(
                    "AI Model", (*CLAUDE_MODELS, FREEAI_MODEL) if freeai_ready else tuple(CLAUDE_MODELS),
                    index=0, format_func=MODEL_LABELS.__getitem__, horizontal=True, key="creative_text_model",
                    help="Reads the pasted details. Does not affect photo processing.",
                )
        if want_image:
            cloudinary_ready = all(cloudinary_credentials())
            bgclear_ready = bool(bgclear_key())
            engine_options = (("cloudinary",) if cloudinary_ready else ()) + ("standard",) + (("bgclear",) if bgclear_ready else ())
            with st.container(key="engine_glass"):
                background_engine = st.radio(
                    "Background Removal Engine", engine_options, index=0,
                    format_func={"cloudinary": "Cloudinary API (refined)", "standard": "Standard",
                                 "bgclear": "bgclear API (free preview)"}.__getitem__,
                    horizontal=True, key="background_engine_choice",
                )
            if not cloudinary_ready:
                st.caption("Cloudinary is not configured. An admin can enable it in Streamlit Secrets.")
if want_image and background_engine == "cloudinary":
    st.caption("Cloudinary sends your photo to an external service and uses credits. If it fails, Standard retries locally. Choose Standard in Advanced settings for photos not approved for external processing.")
elif want_image and background_engine == "bgclear":
    st.caption("bgclear sends your photo to an external service. Use only approved photos.")
if selected_model == FREEAI_MODEL:
    st.caption("FreeAI sends the pasted text to an external provider. Use only dummy or organization-approved details.")

with st.container(key="review_input"):
    generate_label = "Generate image & caption" if want_image and want_caption else "Generate image" if want_image else "Generate caption"
    submitted = st.button(generate_label, type="primary", width="stretch", disabled=not (want_image or want_caption))


def edit_result_details(result):
    revision = result.get("revision", 0)
    reviewed_details, runs_valid = details_fields(result["details"], f"review_{draft}_{revision}")
    selected_slab = None
    if broker == "HDFC" and reviewed_details["total_runs"] is not None:
        runs = reviewed_details["total_runs"]
        slab_path = APP_DIR / "references/template-layouts.json"
        layouts = json.loads(slab_path.read_text(encoding="utf-8"))
        slab_name = next(name for name, layout in layouts.items() if layout["broker"] == "HDFC" and not layout.get("premium_outfit")
                         and layout["min_runs"] <= runs and (layout["max_runs"] is None or runs <= layout["max_runs"]))
        st.info(f"Selected template: **{slab_name}**")
    elif broker == "HDFC" and result.get("image"):
        selected_slab = choose_slab(f"review_slab_{draft}_{revision}", result.get("slab"))
    return reviewed_details, runs_valid, selected_slab

if submitted:
    st.session_state["last_claude_model"] = selected_model
    st.session_state["last_claude_usage"] = None
    st.session_state["last_usage_reused"] = False
    usage_started = time.monotonic()
    usage_status, usage_error = "blocked", "validation"
    generation_id = str(uuid4())
    creative_outcome = "blocked" if want_image else "not_requested"
    failure_reason = None
    usage_images = usage_captions = 0
    usage_details = manual_details if manual_mode else (None if details_text.strip() else {})
    if not want_image and not want_caption:
        failure_reason = "no_output"
        st.error("Select at least one output: image or caption.")
    elif manual_mode and not manual_valid:
        failure_reason = "invalid_manual_details"
        st.error("Check the Runs value, or leave it blank to choose the HDFC slab.")
    else:
        photo_bytes = photo.getvalue() if want_image and photo is not None else None
        suffix = Path(photo.name).suffix.lower() if want_image and photo is not None else ".png"
        if pasted_photo is not None:
            photo_bytes, suffix = pasted_photo
        if want_image and suffix not in ALLOWED_SUFFIXES:
            failure_reason = "photo_format"
            st.error("Upload a JPG, PNG, or WEBP photograph.")
        elif want_image and photo_bytes is not None and (not photo_bytes or len(photo_bytes) > MAX_UPLOAD_BYTES):
            failure_reason = "photo_size"
            st.error("Choose a non-empty photograph that is 12 MB or smaller.")
        else:
            bar = st.progress(0, text="0% · Starting")
            generation_progress = {"percent": 0}
            def report_progress(percent, label):
                generation_progress["percent"] = percent
                bar.progress(percent, text=f"{percent}% · {label}")
            try:
                with studio_busy("Creating your outputs", "Progress follows completed steps, not an estimated time."):
                    new_result = generate(
                        photo_bytes, suffix, details_text, None, broker, want_image, want_caption,
                        model=selected_model, background_engine=background_engine,
                        reviewed_details=manual_details, progress=report_progress, slab=input_slab, fee_shield=fee_shield,
                    )
                    new_result["revision"] = st.session_state.get("result_revision", 0) + 1
                    new_result["generation_id"] = generation_id
                    st.session_state["result_revision"] = new_result["revision"]
                    st.session_state["result"] = new_result
                    st.session_state["edit_photo"] = False
                    reset_result_framing()
                    usage_images = int(bool(st.session_state["result"].get("image")))
                    usage_captions = int(bool(st.session_state["result"].get("caption")))
                    if usage_images:
                        creative_outcome = "created"
                    if (not want_image or usage_images) and (not want_caption or usage_captions):
                        usage_status, usage_error = "success", ""
                    else:
                        usage_status, usage_error = "failure", "generation_error"
                        if want_image and not usage_images:
                            creative_outcome = "render_failed"
                    report_progress(100, "Ready")
            except CreativeError as exc:
                bar.empty()
                usage_error = "generation_error"
                st.error(str(exc))
            except Exception as exc:
                bar.empty()
                usage_error = "unexpected_error"
                st.error(f"Unexpected error: {exc}")
            parsed = st.session_state.get("parsed_details", {})
            if (not manual_mode and parsed.get("text") == details_text.strip() and parsed.get("model") == selected_model
                    and parsed.get("broker") == broker):
                usage_details = parsed.get("details")
            if usage_status != "success":
                if generation_progress["percent"] >= 30:
                    usage_status = "failure"
                if want_image and generation_progress["percent"] >= 50 and not usage_images:
                    creative_outcome = "render_failed"
                failure_reason = (
                    "details_extraction" if usage_details is None else
                    "image_generation" if creative_outcome == "render_failed" else "unexpected"
                )
    attempt_usage = st.session_state["last_claude_usage"] or {}
    if manual_mode or not details_text.strip() or st.session_state["last_usage_reused"] or usage_error == "validation":
        attempt_usage = {"input": 0, "output": 0, "cost": 0}
    elif selected_model == FREEAI_MODEL:
        attempt_usage = {"cost": 0}  # No Claude call for this route.
    output_mode = {(True, True): "Image + caption", (True, False): "Image only",
                   (False, True): "Caption only", (False, False): "No output selected"}
    track_usage(event_id=generation_id, creative_outcome=creative_outcome,
                status=usage_status, images=usage_images, captions=usage_captions,
                failure_reason=failure_reason,
                creative_details=usage_details,
                output_mode=output_mode[(want_image, want_caption)],
                input_tokens=attempt_usage.get("input"), output_tokens=attempt_usage.get("output"),
                cost_inr=attempt_usage.get("cost"), error_code=usage_error,
                duration_ms=(time.monotonic() - usage_started) * 1000)

def update_result(result, *, details=None, framing=None, slab=None):
    updated = generate(
        result.get("source_photo"), result.get("source_suffix", ".png"), "", framing, result["broker"],
        bool(result.get("image")), bool(result.get("caption")), background_engine=result.get("background_engine", "standard"),
        reviewed_details=details if details is not None else result["details"], slab=slab or result.get("slab"),
        fee_shield=result.get("fee_shield", False),
    )
    updated["background_fallback_notice"] = updated.get("background_fallback_notice") or result.get("background_fallback_notice")
    if result.get("caption_variant") is not None:
        updated["caption_variant"] = result["caption_variant"]
    updated["revision"] = result.get("revision", 0)
    for key in ("generation_id", "quality_feedback", "feedback_pending"):
        if key in result:
            updated[key] = result[key]
    st.session_state["result"] = updated
    return updated


result = st.session_state.get("result")
if result and ((want_image and result.get("image")) or (want_caption and result.get("caption"))):
    section_heading("03", "Your results")
    if result.get("slab") and broker == "HDFC":
        st.caption(f"Template: {result['slab']}" + (" · Shield design" if result.get("fee_shield") else ""))
    with st.expander("Review or correct details"):
        st.caption("Apply corrections to the existing image and caption without asking the AI to read the text again.")
        edited, ready, selected_slab = edit_result_details(result)
        if st.button("Apply corrections", disabled=not ready):
            try:
                with studio_busy("Updating your creative", "Using your corrected details."):
                    result = update_result(result, details=edited, framing=result.get("applied_framing"), slab=selected_slab)
                st.success("Details updated.")
            except CreativeError as exc:
                st.error(str(exc))

caption = result.get("caption") if result and want_caption else None
caption_variant = result.get("caption_variant") if caption else None
if caption_variant is not None:
    caption = build_whatsapp_caption(result["details"], result["broker"], variant=caption_variant)
show_results = result and ((want_image and result.get("image")) or caption)
if result and want_image and result.get("image"):
    st.subheader("Campaign image")
    if result.get("background_fallback_notice"):
        st.warning(result["background_fallback_notice"])
    if result.get("background_engine") == "cloudinary":
        st.caption("Background removed with Cloudinary")
    elif result.get("background_engine") == "bgclear":
        st.caption("Background removed with bgclear (free preview)")
    preview = st.empty()
    if not result.get("source_photo"):
        st.caption("No RM photo was supplied.")
    elif not st.session_state.get("edit_photo"):
        if st.button("Edit photo"):
            load_result_framing(result.get("applied_framing", {}))
            st.session_state["edit_photo"] = True
            st.rerun()
    else:
        st.caption("Use the arrows to move the portrait in small steps, or use the sliders for larger changes.")
        arrows = st.columns(4)
        for column, (label, axis, step) in zip(arrows, (
            ("← Left", "result_x", -5), ("→ Right", "result_x", 5),
            ("↑ Up", "result_y", -5), ("↓ Down", "result_y", 5),
        )):
            column.button(label, on_click=nudge_result, args=(axis, step), width="stretch")
        zoom = st.slider("Zoom", 0.25, 4.0, step=0.05, format="%.2f×", key="result_zoom")
        axes = st.columns(2)
        x = axes[0].slider("Horizontal position", -150, 150, step=1, key="result_x")
        y = axes[1].slider("Vertical position", -150, 150, step=1, key="result_y")
        apply, reset, done = st.columns(3)
        apply_framing = apply.button("Apply crop", type="primary", width="stretch")
        reset_framing = reset.button("Reset crop", on_click=reset_result_framing, width="stretch")
        if done.button("Done", width="stretch"):
            st.session_state["edit_photo"] = False
            st.rerun()
        if apply_framing or reset_framing:
            framing = {} if reset_framing else {"zoom": zoom, "x": x / 100, "y": y / 100}
            try:
                with studio_busy("Adjusting the portrait", "Reusing your cutout with the new framing."):
                    result = update_result(result, framing=framing)
                st.success("Crop updated.")
            except CreativeError as exc:
                st.error(str(exc))
    preview.image(result["image"], width="stretch")
    safe_name = re.sub(r"[^a-z0-9]+", "-", (result["details"].get("rm_name") or "").lower()).strip("-") or "rm"
    runs = result["details"].get("total_runs")
    run_suffix = f"-{runs}-runs" if runs is not None else ""
    filename = (f"hdfc-year-end-bonanza-{safe_name}{run_suffix}.png"
                if broker == "HDFC" else f"smc-rain-of-rewards-{safe_name}.png")
    share_component = register_component(
        "share_creative", html='<div class="image-actions"><button type="button" id="share-image">Share Image</button>'
                               '<button type="button" id="copy-image">Copy Image</button></div><p role="status"></p>',
        css=""".image-actions { display:flex; flex-wrap:wrap; gap:0.5rem; }
          button { flex:1 1 14rem; min-height:48px; font:600 1rem system-ui; cursor:pointer;
          border-radius:999px; border:1px solid #1559be; color:#FFFFFF;
          background:#1559be; padding:0.5rem 1rem; box-shadow:inset 0 1px 0 #ffffff55; }
          button:hover:not(:disabled) { background:#104caa; }
          button:active:not(:disabled) { background:#103e84; }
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
    if want_image and result.get("image") and result.get("generation_id") and (
        (secret("USAGE_WEBHOOK_URL") or os.environ.get("USAGE_WEBHOOK_URL"))
        and (secret("USAGE_WEBHOOK_SECRET") or os.environ.get("USAGE_WEBHOOK_SECRET"))
    ):
        with st.container(key="creative_feedback"):
            st.markdown("**Is this creative proper?**")
            st.caption("Optional · Your answer helps us measure creative quality.")
            if result.get("quality_feedback"):
                st.caption(f"Feedback saved: {result['quality_feedback']}. Thank you.")
            else:
                pending = result.get("feedback_pending")
                generation_id = result["generation_id"]
                if pending:
                    st.caption(f"Your answer was {pending['vote']}, but saving hasn’t been confirmed.")
                    send_vote = st.button("Retry saving feedback", key=f"retry_{generation_id}")
                else:
                    yes_col, no_col = st.columns(2)
                    yes = yes_col.button("Yes", key=f"yes_{generation_id}", width="stretch")
                    no = no_col.button("No", key=f"no_{generation_id}", width="stretch")
                    send_vote = yes or no
                    if send_vote:
                        pending = {"event_id": str(uuid4()), "vote": "Yes" if yes else "No"}
                        result["feedback_pending"] = pending
                if send_vote:
                    if track_usage(action="feedback", event_id=pending["event_id"],
                                   generation_id=generation_id, feedback=pending["vote"]):
                        result["quality_feedback"] = pending["vote"]
                        result.pop("feedback_pending", None)
                        st.rerun()
                    st.warning("Couldn’t confirm that your feedback was saved. You can retry or keep using the creative.")
    st.button("Start fresh", key="start_fresh_results", on_click=start_fresh,
              help="Clear the current photo, details, and outputs. Keep your selections.")

with st.container(key="studio_footer"):
    st.html('<hr class="studio-footer">')
    st.caption("When tracking is enabled, submitted creative details, usage and optional feedback are saved to the private team Sheet. Photos and raw pasted text are not saved there.")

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
