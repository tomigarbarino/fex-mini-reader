from __future__ import annotations

import os
import time
from typing import Any

from anthropic import Anthropic

MODEL = "claude-sonnet-4-5"
MAX_TOKENS = 8000
TIMEOUT_S = 600


def get_client(api_key: str) -> Anthropic:
    return Anthropic(api_key=api_key)


def configured_model() -> str:
    return os.getenv("FEX_ANTHROPIC_MODEL", "").strip() or MODEL


def query_claude(client: Anthropic, system_msg: str, user_msg: str) -> tuple[str, float]:
    """Query Claude and return the raw text response plus round-trip latency (s)."""
    messages: list[dict[str, Any]] = [{"role": "user", "content": user_msg}]

    start = time.perf_counter()
    response = client.messages.create(
        model=configured_model(),
        max_tokens=MAX_TOKENS,
        timeout=TIMEOUT_S,
        system=system_msg,
        messages=messages,
    )
    latency_s = round(time.perf_counter() - start, 4)
    return response.content[0].text, latency_s
