"""Small helpers shared by the relay and world connections."""

from __future__ import annotations

import json
from typing import Any


def tool_json(result: Any) -> dict:
    """Read the JSON object out of an MCP tool result."""
    sc = getattr(result, "structured_content", None)
    if isinstance(sc, dict):
        return sc
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if text:
            try:
                data = json.loads(text)
                return data if isinstance(data, dict) else {"value": data}
            except json.JSONDecodeError:
                return {"text": text}
    return {}
