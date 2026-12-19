"""The client's world: one MCP connection to world.mcp_url.

Restaurant picture: the order slip comes with a key to the client's building.
mcp_url is the address, factory_token is the key for the build phase
(view, ask_person, mark_build_complete, report_change_live), and app_token is
the key the running app uses for live services in the shift.

Tokens are never logged.
"""

from __future__ import annotations

import asyncio
import random
import time
from typing import Any

import httpx2 as httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .mcp_util import tool_json

# Errors where trying again later can help (service brownout, network blip).
CALL_TIMEOUT = 12  # seconds per world call before we retry
SLOW_CALL_TIMEOUT = 45  # people answer slowly (ask_person)
SLOW_WORLD_TOOLS = {"ask_person", "view", "mark_build_complete", "report_change_live"}

RETRYABLE = ("503", "502", "504", "timeout", "temporarily", "unavailable", "rate",
             # 19 Dec: under load Sim Hours answered "Internal server error", "server is busy",
             # "the relay failed; try again" and empty errors; the program team said retry them.
             "internal", "server error", "busy", "try again")
# Keep retrying a busy service for this long. A delivery has 60 s (contract guide,
# deliver row), and one ticket makes several calls, so one call gets at most 25 s.
RETRY_BUDGET_S = 25.0
MAX_WAIT_S = 4.0
# Opening the connection: on 18 Dec night trainees saw `initialize` hang 20-45 s with the
# app token. Give up after 20 s so one delivery stays inside its 60 s; the app answers
# "deferred" and the delivery goes on the retry list (appkit, front_door.retry_deferred).
INIT_TIMEOUT_S = 20


def _jitter(wait: float) -> float:
    """A random part of the wait, so clients that failed together don't all retry together."""
    return wait * random.uniform(0.5, 1.0)


class WorldError(Exception):
    def __init__(self, tool: str, code: str, message: str) -> None:
        super().__init__(f"{tool}: {code}: {message}")
        self.tool = tool
        self.code = code
        self.message = message


def unwrap(data: dict, is_error: bool) -> tuple[bool, dict, str, str]:
    """Open the world's envelopes. Returns (ok, payload, error_code, error_text).

    Layer 1 (world):   {"ok": true, "data": ..., "error": null, "grade": null}
    Layer 2 (service): {"status": "ok", "replayed": false, "response": {...}}
    """
    if isinstance(data, dict) and "ok" in data and "data" in data:
        if not data.get("ok"):
            err = data.get("error")
            err = err if isinstance(err, dict) else {"code": "error", "message": str(err)}
            if not err.get("code") and not str(err.get("message") or "").strip():
                return False, {}, "empty_error", ""  # server overload, not a real answer (19 Dec)
            return False, {}, str(err.get("code") or "error"), str(err.get("message") or err)
        data = data.get("data")
    if isinstance(data, dict) and "response" in data and "status" in data:
        status = str(data.get("status")).lower()
        if status not in ("ok", "success", "200"):
            return False, {}, status, str(data.get("response"))[:400]
        data = data.get("response")
    if not isinstance(data, dict):
        data = {"value": data}
    if is_error:
        err = data.get("error") if isinstance(data.get("error"), dict) else {}
        return False, data, str(data.get("code") or err.get("code") or "error"), \
            str(data.get("text") or err.get("message") or data)
    return True, data, "", ""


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
        try:
            async with asyncio.timeout(INIT_TIMEOUT_S):
                await self.session.initialize()
        except BaseException:
            await self.__aexit__(None, None, None)  # close the half-open connection
            raise
        return self

    async def __aexit__(self, *exc: Any) -> None:
        for cm in (self._session_cm, self._streams_cm, self._http):
            try:
                await cm.__aexit__(None, None, None)
            except BaseException:  # a broken connection may raise CancelledError here
                pass

    async def _reconnect(self) -> None:
        """Leave a stuck connection behind and open a new one."""
        try:
            await self.__aenter__()
        except Exception:
            await asyncio.sleep(1)

    async def list_tools(self) -> list[dict]:
        assert self.session is not None
        res = await self.session.list_tools()
        return [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
            for t in res.tools
        ]

    async def call(self, tool: str, args: dict, tries: int = 12,
                   budget_s: float = RETRY_BUDGET_S) -> dict:
        """Call one world tool. Retries brownouts (503 etc.) with waits 1, 2, 4, 4 ... s
        until `budget_s` seconds have passed. Run 2 lost TK-122 because the help desk
        stayed down longer than our old 1+2+4 s of retries."""
        assert self.session is not None
        start = time.monotonic()
        wait = 1.0
        for attempt in range(1, tries + 1):
            limit = SLOW_CALL_TIMEOUT if tool in SLOW_WORLD_TOOLS else CALL_TIMEOUT
            time_left = budget_s - (time.monotonic() - start)
            last = attempt >= tries or time_left <= 0
            try:
                # A hung call must not eat the 60 s delivery deadline: give up after
                # `limit` seconds and retry on a fresh connection
                # (safe: every write carries an idempotency_key).
                result = await self.session.call_tool(tool, args, read_timeout_seconds=limit)
            except Exception as e:
                if not last:
                    await self._reconnect()
                    continue
                raise WorldError(tool, "timeout", f"{type(e).__name__}: no answer in {limit} s")
            ok, data, code, text = unwrap(tool_json(result), bool(getattr(result, "is_error", False)))
            if ok:
                return data
            retryable = code == "empty_error" or any(w in f"{code} {text}".lower() for w in RETRYABLE)
            time_left = budget_s - (time.monotonic() - start)
            if retryable and attempt < tries and time_left > wait:
                await asyncio.sleep(_jitter(wait))
                wait = min(wait * 2, MAX_WAIT_S)
                continue
            raise WorldError(tool, code, text[:500])
        raise WorldError(tool, "retries_exhausted", "")
