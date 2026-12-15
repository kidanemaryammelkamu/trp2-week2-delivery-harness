"""The client's world: one MCP connection to world.mcp_url.

Restaurant picture: the order slip comes with a key to the client's building.
mcp_url is the address, factory_token is the key for the build phase
(view, ask_person, mark_build_complete, report_change_live), and app_token is
the key the running app uses for live services in the shift.

Tokens are never logged.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx2 as httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .mcp_util import tool_json

# Errors where trying again later can help (service brownout, network blip).
RETRYABLE = ("503", "502", "504", "timeout", "temporarily", "unavailable", "rate")


class WorldError(Exception):
    def __init__(self, tool: str, code: str, message: str) -> None:
        super().__init__(f"{tool}: {code}: {message}")
        self.tool = tool
        self.code = code
        self.message = message


def is_real_world(world: dict | None) -> bool:
    """During Check contract the world address is fake: never call it."""
    return bool(world) and str(world.get("mcp_url", "")).startswith("https://")


class WorldClient:
    """Use as: async with WorldClient(world, "factory") as w: await w.call(...)"""

    def __init__(self, world: dict, key: str = "factory") -> None:
        self.url = world["mcp_url"]
        self.token = world[f"{key}_token"]
        self._stack: list[Any] = []
        self.session: ClientSession | None = None

    async def __aenter__(self) -> "WorldClient":
        http = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {self.token}"},
            timeout=httpx.Timeout(60, connect=15),
        )
        self._http = await http.__aenter__()
        self._streams_cm = streamable_http_client(self.url, http_client=self._http)
        read, write, *_ = await self._streams_cm.__aenter__()
        self._session_cm = ClientSession(read, write)
        self.session = await self._session_cm.__aenter__()
        await self.session.initialize()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        for cm in (self._session_cm, self._streams_cm, self._http):
            try:
                await cm.__aexit__(None, None, None)
            except Exception:
                pass

    async def list_tools(self) -> list[dict]:
        assert self.session is not None
        res = await self.session.list_tools()
        return [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
            for t in res.tools
        ]

    async def call(self, tool: str, args: dict, tries: int = 4) -> dict:
        """Call one world tool. Retries brownouts with growing waits (1, 2, 4 s)."""
        assert self.session is not None
        wait = 1.0
        for attempt in range(1, tries + 1):
            result = await self.session.call_tool(tool, args)
            data = tool_json(result)
            if not getattr(result, "is_error", False):
                return data
            err = data.get("error") if isinstance(data.get("error"), dict) else {}
            code = str(data.get("code") or err.get("code") or "error")
            text = str(data.get("text") or err.get("message") or data)
            if attempt < tries and any(w in text.lower() for w in RETRYABLE):
                await asyncio.sleep(wait)
                wait *= 2
                continue
            raise WorldError(tool, code, text[:500])
        raise WorldError(tool, "retries_exhausted", "")
