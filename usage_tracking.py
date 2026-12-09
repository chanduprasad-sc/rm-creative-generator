"""Best-effort metadata-only logging. Never send portraits or creative details."""
import logging
from datetime import datetime, timezone
from uuid import uuid4

import requests


def record_event(state, endpoint, token, *, action="generate", broker="", status="success",
                 images=0, captions=0, error_code="", duration_ms=0,
                 output_mode=None, input_tokens=None, output_tokens=None, cost_inr=None,
                 slack_channel_id=None):
    if not endpoint or not token:
        return False
    state.setdefault("usage_session_id", str(uuid4()))
    event = {
        "event_id": str(uuid4()), "timestamp": datetime.now(timezone.utc).isoformat(),
        "session_id": state["usage_session_id"],
        "operator": str(state.get("usage_operator", ""))[:80],
        "action": action, "broker": broker, "status": status,
        "images": int(images), "captions": int(captions),
        "error_code": error_code, "duration_ms": max(0, int(duration_ms)),
    }
    if action == "generate" and output_mode is not None:
        event.update(output_mode=output_mode, input_tokens=input_tokens,
                     output_tokens=output_tokens, cost_inr=cost_inr)
    if action == "generate" and slack_channel_id:
        event["slack_channel_id"] = slack_channel_id
    # Bounded session-local retry queue. Stable event IDs let the receiver deduplicate.
    queue = state.setdefault("usage_pending", [])
    queue.append(event)
    del queue[:-50]
    try:
        response = requests.post(endpoint, json={"secret": token, "events": list(queue)}, timeout=(2, 4))
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict) or body.get("ok") is not True:
            return False
        queue.clear()
        return True
    except (requests.RequestException, ValueError):
        logging.getLogger(__name__).warning("Usage delivery unavailable; queued for next action")
        return False
