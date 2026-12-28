"""Best-effort logging of usage and approved creative fields, never raw inputs or portraits."""
import logging
from datetime import datetime, timezone
from uuid import uuid4

import requests

CREATIVE_FIELDS = (
    "rm_name", "branch", "bm", "ch", "sh", "rh", "zh", "am", "zm",
    "total_runs", "total_fees", "reward_points", "ftd_runs", "ftd_subscription",
)


def record_event(state, endpoint, token, *, action="generate", broker="", status="success",
                 images=0, captions=0, error_code="", duration_ms=0,
                 output_mode=None, input_tokens=None, output_tokens=None, cost_inr=None,
                 slack_channel_id=None, creative_details=None, failure_reason=None,
                 event_id=None, creative_outcome=None, generation_id=None, feedback=None):
    if not endpoint or not token:
        return False
    state.setdefault("usage_session_id", str(uuid4()))
    event = {
        "event_id": event_id or str(uuid4()), "timestamp": datetime.now(timezone.utc).isoformat(),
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
    if action == "generate" and output_mode is not None and not slack_channel_id:
        event["source"] = "app"
    if action == "generate" and status in ("failure", "blocked") and failure_reason:
        event["failure_reason"] = failure_reason
    if action == "generate" and creative_outcome is not None:
        event["creative_outcome"] = creative_outcome
    if action == "feedback":
        event.update(generation_id=generation_id, feedback=feedback)
    if action == "generate" and creative_details:
        fields = {}
        for name in CREATIVE_FIELDS:
            value = creative_details.get(name)
            if name == "total_runs":
                if type(value) is int and 0 <= value <= 2**53 - 1:
                    fields[name] = value
                elif type(value) is int and value >= 0:
                    fields[name] = str(value)[:100]
            elif isinstance(value, str) and value.strip():
                fields[name] = value.strip()[:100]
        if fields:
            event["creative_details"] = fields
    # Bounded session-local retry queue. Stable event IDs let the receiver deduplicate.
    queue = state.setdefault("usage_pending", [])
    # A feedback retry keeps the same event ID and stays behind its generation.
    if not any(queued["event_id"] == event["event_id"] for queued in queue):
        queue.append(event)
    del queue[:-50]
    try:
        response = requests.post(endpoint, json={"secret": token, "events": list(queue)}, timeout=(2, 4))
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict) or body.get("ok") is not True:
            return False
        queue.clear()
        return event["event_id"] not in (body.get("rejected") or ())
    except (requests.RequestException, ValueError):
        logging.getLogger(__name__).warning("Usage delivery unavailable; queued for next action")
        return False
