"""Estimate direct Claude API charges from the usage reported for a request."""
from math import isfinite
import re

# Standard short-context rates per million tokens, USD.
# https://platform.claude.com/docs/en/about-claude/pricing
RATES = {
    "claude-haiku-4-5": (1, 5),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-4-5": (3, 15),
    "claude-sonnet-4-6": (3, 15),
    "claude-sonnet-5": (2, 10),
    "claude-sonnet-5-5": (2, 10),
}


def summarize_usage(model, usage, usd_inr):
    if not isinstance(usage, dict):
        return None
    input_count = usage.get("input_tokens")
    output_count = usage.get("output_tokens")
    if any(type(n) is not int or n < 0 for n in (input_count, output_count)):
        return None
    cache_read = usage.get("cache_read_input_tokens") or 0
    cache_write = usage.get("cache_creation_input_tokens") or 0
    base_model = re.sub(r"-(?:latest|\d{8})$", "", model)
    rates = RATES.get(base_model)
    # This app does not send cache writes. If billing differs from that case,
    # display the counts without guessing the charge.
    cost = None
    exchange_rate = None
    try:
        rate = float(usd_inr)
        if isfinite(rate) and rate > 0:
            exchange_rate = rate
    except (ValueError, TypeError):
        pass
    total_input = input_count + cache_read + cache_write
    if rates and exchange_rate and not cache_write and total_input <= 100_000:
        cost = (rates[0] * (input_count + 0.1 * cache_read) + rates[1] * output_count) / 1_000_000 * exchange_rate
    return {"input": total_input, "output": output_count, "cost": cost, "rate": exchange_rate}
