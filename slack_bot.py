"""Socket Mode bot for approved DMs and explicitly allowed Slack channels."""
from collections import OrderedDict
import logging
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Lock
import time
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from PIL import Image, UnidentifiedImageError
import requests

from claude_usage import summarize_usage
from creative_core import MAX_UPLOAD_BYTES, CreativeError, build_whatsapp_caption, extract_with_claude, render_creative
from usage_tracking import record_event

LOG = logging.getLogger(__name__)
BROKER_LINE = re.compile(r"\s*Broker\s*:\s*(HDFC|SMC)\s*", re.IGNORECASE)
BARE_BROKER = re.compile(r"\s*(HDFC|SMC)\s*", re.IGNORECASE)
OUTFIT_LINE = re.compile(r"\s*(?:Premium )?Outfit\s*:\s*(suit|blazer)\s*", re.IGNORECASE)
CREATIVE_FIELD = re.compile(
    r"\s*(?:RM(?: name)?|relationship manager|branch(?: name)?|BM|AM|ZM|CH|ZH|RH|SH|"
    r"branch manager|area manager|zonal manager|cluster head|zonal head|regional head|state head|"
    r"(?:total |FTD )?runs|(?:total |subs |subscription )?fees|(?:FTD )?subscription(?: fees| value)?|reward points)\s*:",
    re.IGNORECASE,
)
FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
HELP = "Attach one JPEG, PNG or WEBP photo and put Broker: HDFC or Broker: SMC on its own line, with the RM details in the same message."


class InputError(ValueError):
    pass


def parse_request(event, bot_user_id=None):
    files = event.get("files") or []
    text = (event.get("text") or "").strip()
    if bot_user_id:
        text = re.sub(r"<@" + re.escape(bot_user_id) + r"(?:\|[^>]+)?>[ \t]*[:,]?[ \t]*", "", text).strip()
    lines = text.splitlines()
    matches = [(i, match[1].upper()) for i, line in enumerate(lines) if (match := BROKER_LINE.fullmatch(line))]
    if len({name for _, name in matches}) > 1:
        raise InputError("Please include only one broker: HDFC or SMC.")
    if matches:
        broker_index, broker = matches[0]
    else:
        legacy = BARE_BROKER.fullmatch(lines[0]) if lines else None
        broker_index, broker = 0, legacy[1].upper() if legacy else None
    labeled_preamble = [line for line in lines[:broker_index] if CREATIVE_FIELD.match(line) or OUTFIT_LINE.fullmatch(line)]
    details = "\n".join(labeled_preamble + lines[broker_index + 1:]).strip()
    if not broker or not details or len(files) != 1 or not files[0].get("id"):
        raise InputError(HELP)
    if len(details) > 8000:
        raise InputError("Please keep the creative details under 8,000 characters.")
    return broker, details, files[0]["id"]


def download_photo(client, file_id, token, folder):
    item = client.files_info(file=file_id)["file"]
    if item.get("mode") != "hosted" or item.get("is_external"):
        raise InputError("Upload the actual photo to Slack instead of sharing an external file link.")
    url = item.get("url_private_download") or item.get("url_private") or ""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "files.slack.com":
        raise InputError("I couldn't access that Slack attachment. Please attach the photo again.")
    if (item.get("size") or 0) > MAX_UPLOAD_BYTES:
        raise InputError("Please attach a photo smaller than 12 MB.")
    path = folder / "input"
    with requests.get(url, headers={"Authorization": f"Bearer {token}"},
                      stream=True, allow_redirects=False, timeout=(5, 25)) as response:
        if response.status_code != 200:
            raise InputError("I couldn't download that attachment. Please attach the photo again.")
        size = 0
        with path.open("wb") as output:
            for chunk in response.iter_content(chunk_size=65536):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise InputError("Please attach a photo smaller than 12 MB.")
                output.write(chunk)
    try:
        with Image.open(path) as image:
            suffix = FORMATS.get(image.format)
            if not suffix or image.width * image.height > 25_000_000 or getattr(image, "is_animated", False):
                raise InputError("Use a single JPEG, PNG or WEBP photo under 25 megapixels.")
            image.verify()
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise InputError("That attachment could not be read as a photo. Try a different JPEG or PNG.") from exc
    return path.rename(folder / ("portrait" + suffix))


def log_attempt(body, event, broker, started, usage, delivered, *, creative_details=None, failure_reason=None):
    try:
        user = event["user"]
        session_id = str(uuid5(NAMESPACE_URL, f"slack:{body.get('team_id', '')}:{user}"))
        record_event(
            {"usage_session_id": session_id, "usage_operator": f"Slack {user}"},
            os.getenv("USAGE_WEBHOOK_URL", ""), os.getenv("USAGE_WEBHOOK_SECRET", ""),
            broker=broker, output_mode="Image + caption", status="success" if delivered else "failure",
            slack_channel_id=event["channel"],
            creative_details=creative_details,
            failure_reason=failure_reason,
            images=int(delivered), captions=int(delivered),
            input_tokens=usage.get("input"), output_tokens=usage.get("output"), cost_inr=usage.get("cost"),
            error_code="" if delivered else "generation_error", duration_ms=(time.monotonic() - started) * 1000,
        )
    except Exception as exc:
        LOG.warning("Optional Slack usage tracking skipped (%s)", type(exc).__name__)


class CreativeBot:
    def __init__(self, token, api_key, model, allowed_users, allowed_channels=()):
        self.token, self.api_key, self.model = token, api_key, model
        self.allowed_users = allowed_users
        self.allowed_channels = frozenset(allowed_channels)
        self.seen = OrderedDict()
        self.lock = Lock()
        self.render_slot = Lock()

    def handle(self, body, event, client, *, bot_user_id=None):
        channel, timestamp = event.get("channel"), event.get("ts")
        user = event.get("user") or ""
        mention = event.get("type") == "app_mention"
        if (not re.fullmatch(r"[UW][A-Z0-9]+", user) or user == bot_user_id
                or event.get("bot_id") or event.get("bot_profile")
                or event.get("subtype") not in (None, "file_share")):
            return
        if not channel or not timestamp:
            return
        if mention:
            if channel not in self.allowed_channels or not bot_user_id or body.get("is_ext_shared_channel"):
                return
        elif event.get("channel_type") != "im" or user not in self.allowed_users:
            return
        with self.lock:
            key = (channel, timestamp)
            if key in self.seen:
                return
            self.seen[key] = None
            if len(self.seen) > 2048:
                self.seen.popitem(last=False)
        thread = event.get("thread_ts") or timestamp

        def reply(text):
            client.chat_postMessage(channel=channel, thread_ts=thread, text=text,
                                    mrkdwn=True, unfurl_links=False, unfurl_media=False)

        def notify(text):
            reply(f"<@{user}> {text}")

        try:
            broker, details_text, file_id = parse_request(event, bot_user_id if mention else None)
        except InputError as exc:
            notify(str(exc))
            return
        if not self.render_slot.acquire(blocking=False):
            notify("I’m processing another creative. Please resend your photo and details in a minute.")
            return
        started, delivered, usage = time.monotonic(), False, {}
        details = None
        stage = "download"

        def save_usage(model, counts):
            usage.update(summarize_usage(model, counts, os.getenv("USD_INR_RATE", "93")) or {})

        try:
            reply(f"Generating your {broker} creative…")
            with TemporaryDirectory(prefix="rm-slack-") as directory:
                folder = Path(directory)
                photo = download_photo(client, file_id, self.token, folder)
                stage = "details extraction"
                outfit = "suit"
                if broker == "HDFC":
                    fields = details_text.splitlines()
                    choices = [match[1].lower() for line in fields if (match := OUTFIT_LINE.fullmatch(line))]
                    if choices:
                        outfit = choices[-1]
                        details_text = "\n".join(line for line in fields if not OUTFIT_LINE.fullmatch(line))
                details = extract_with_claude(details_text, broker, api_key=self.api_key,
                                              model=self.model, on_usage=save_usage)
                output = folder / "creative.png"
                stage = "image rendering"
                rendered = render_creative(photo, details, output, broker=broker,
                                           **({"premium_outfit": outfit} if outfit != "suit" else {}))
                caption = build_whatsapp_caption(details, broker)
                caption = caption.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                caption = caption.replace("```", "''' ")
                stage = "Slack upload"
                client.files_upload_v2(
                    channel=channel, thread_ts=thread, file=str(output),
                    filename=f"{broker.lower()}-creative.png", title=f"{broker} creative",
                )
                stage = "posting the caption"
                notice = (rendered or {}).get("premium_notice")
                notify("Your creative is ready.\n" + (notice + "\n" if notice else "")
                       + "WhatsApp caption (copy the text below):\n```" + caption + "```")
                delivered = True
        except InputError as exc:
            notify(str(exc))
        except Exception as exc:
            LOG.warning("Creative failed during %s (%s)", stage, type(exc).__name__)
            reason = exc.slack_reason if isinstance(exc, CreativeError) else None
            notify(reason or f"I couldn’t finish the creative during {stage}. Ask the bot admin to check the logs.")
        finally:
            self.render_slot.release()
            reasons = {"download": "photo_download", "details extraction": "details_extraction",
                       "image rendering": "image_generation", "Slack upload": "slack_upload",
                       "posting the caption": "slack_caption"}
            log_attempt(body, event, broker, started, usage, delivered, creative_details=details,
                        failure_reason=None if delivered else reasons[stage])


def main():
    from dotenv import load_dotenv
    from slack_bolt import App
    from slack_bolt.adapter.socket_mode import SocketModeHandler

    load_dotenv(Path(__file__).resolve().parent / ".env")
    token = os.getenv("SLACK_BOT_TOKEN", "")
    app_token = os.getenv("SLACK_APP_TOKEN", "")
    key = os.getenv("ANTHROPIC_API_KEY", "")
    allowed = {part for part in re.split(r"[,\s]+", os.getenv("SLACK_ALLOWED_USERS", ""))
               if re.fullmatch(r"[UW][A-Z0-9]+", part)}
    channels = {part for part in re.split(r"[,\s]+", os.getenv("SLACK_ALLOWED_CHANNELS", ""))
                if re.fullmatch(r"[CG][A-Z0-9]+", part)}
    if not token.startswith("xoxb-") or not app_token.startswith("xapp-") or not key or not (allowed or channels):
        raise SystemExit("Set the Slack tokens, ANTHROPIC_API_KEY and at least one approved user or channel (see SLACK_SETUP.md).")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    app = App(token=token)
    bot = CreativeBot(token, key, os.getenv("CLAUDE_MODEL", "claude-haiku-5-5"), allowed, channels)
    @app.event("message")
    def handle_message(body, event, client):
        bot.handle(body, event, client)

    @app.event("app_mention")
    def handle_mention(body, event, client, context):
        bot.handle(body, event, client, bot_user_id=context.bot_user_id)

    LOG.info("Starting Slack bot for %d approved DM users and %d channels open to members", len(allowed), len(channels))
    SocketModeHandler(app, app_token).start()


if __name__ == "__main__":
    main()
