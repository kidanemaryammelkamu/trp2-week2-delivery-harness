"""The relay worker: our waiter on one open phone line to Sim Hours.

Loop: endpoint_inbox_next -> (ack only slow work) -> handle -> endpoint_reply.

- ONE MCP session is opened and reused (reconnecting per message is too slow
  for the 5 s health check).
- Several pollers share that session, so a slow delivery never blocks a
  health check.
- Fast items are answered directly without an ack; an ack is only sent for
  work that may take longer than the 30 s re-offer window.
"""

from __future__ import annotations

import asyncio
import random
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx2 as httpx
from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .front_door import RETRY_EVERY_S, FrontDoor, ToolError, redact
from .mcp_util import tool_json
from .store import STATE_DIR, Store

POLLERS = 2  # leave free lines for replies and acks: with 4 polls open, answers waited 8-18 s (19 Dec check)
SLOW_TOOLS = {"deliver"}  # these get an ack before we start working
# Answered on the event loop at once, never queued behind busy deliveries in the thread
# pool: Sim Hours drops an order (or change order) not answered within 10 s (19 Dec).
FAST_TOOLS = {"submit_order", "describe", "order_status"}
POLL_FAILS_BEFORE_RECONNECT = 3

LOG_FILE = STATE_DIR / "relay.log"


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    STATE_DIR.mkdir(exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def leaf_errors(exc: BaseException) -> list[BaseException]:
    """The real errors inside (nested) ExceptionGroups, for the log."""
    inner = getattr(exc, "exceptions", None)
    if not inner:
        return [exc]
    return [leaf for e in inner for leaf in leaf_errors(e)]


class RelayWorker:
    def __init__(self, door: FrontDoor, orders: "OrderWorker | None" = None) -> None:
        load_dotenv(Path(__file__).resolve().parent.parent / ".env")
        self.url = os.environ["SIMHOURS_RELAY_URL"]
        self.key = os.environ["SIMHOURS_RELAY_KEY"]  # never logged
        self.door = door
        self.orders = orders
        self.session: ClientSession | None = None
        self.stop = asyncio.Event()

    # ---- connection, kept open and reused --------------------------------
    async def run_forever(self) -> None:
        if self.orders is not None:
            loop = asyncio.get_running_loop()
            # submit_order runs in a worker thread; hand the new order to the event loop.
            self.door.on_new_order = lambda oid: loop.call_soon_threadsafe(self.orders.start, oid)
            self.orders.resume_unfinished()
        self._retries = asyncio.create_task(self._retry_loop())  # kept, so it is not garbage-collected
        backoff = 1
        while not self.stop.is_set():
            self.connected_at = 0.0
            try:
                await self._run_once()
                backoff = 1
            except Exception as exc:  # network drop, server restart, ...
                if self.connected_at and time.monotonic() - self.connected_at >= 10:
                    backoff = 1  # it worked for a while: reconnect at once, do not keep growing
                why = "; ".join(f"{type(e).__name__}: {e}" for e in leaf_errors(exc))
                wait = backoff + random.uniform(0, backoff / 2)  # growing waits with a little randomness
                log(f"relay connection lost: {why[:300]}; retry in {wait:.1f}s")
                await asyncio.sleep(wait)
                backoff = min(backoff * 2, 16)  # repeated failures: 1, 2, 4, 8, 16 s (program team advice)

    async def _retry_loop(self) -> None:
        """The "call back" board: deliveries an outage stopped are tried again every minute.
        It runs on its own, so it keeps going while the relay line reconnects."""
        while not self.stop.is_set():
            await asyncio.sleep(RETRY_EVERY_S)
            try:
                done = await asyncio.to_thread(self.door.retry_deferred)
                if done:
                    log(f"retry after outage worked for {len(done)} deliveries: {done[:5]}")
            except Exception as e:  # never let the retry helper stop the harness
                log(f"retry helper error: {type(e).__name__}: {e}")

    async def _run_once(self) -> None:
        headers = {"Authorization": f"Bearer {self.key}"}
        async with httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(60, connect=15)) as http:
            async with streamable_http_client(self.url, http_client=http) as (read, write, *_):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    self.session = session
                    self.connected_at = time.monotonic()
                    log(f"connected to relay; {POLLERS} pollers waiting for work")
                    await asyncio.gather(*(self._poll(i) for i in range(POLLERS)))

    async def _call(self, name: str, args: dict, timeout: float = 30) -> dict:
        assert self.session is not None
        # Heartbeat: a relay call that hangs (run 1 froze for 9 minutes) raises here,
        # the poll loop fails, and run_forever opens a fresh connection.
        result = await self.session.call_tool(name, args, read_timeout_seconds=timeout)
        return tool_json(result)

    # ---- polling ----------------------------------------------------------
    async def _poll(self, n: int) -> None:
        fails = 0
        while not self.stop.is_set():
            try:
                got = await self._call("endpoint_inbox_next", {"wait_s": 20}, timeout=35)
                fails = 0
            except Exception as e:
                # 19 Dec run 4: one slow poll tore the whole line down, and the run's only
                # submit_order arrived while we were reconnecting. Now a poll that fails is
                # simply asked again on the same line; only 3 failures in a row reconnect.
                fails += 1
                if fails >= POLL_FAILS_BEFORE_RECONNECT:
                    raise
                log(f"poller {n}: {type(e).__name__}: {str(e)[:120]}; asking again on the same line")
                await asyncio.sleep(1)
                continue
            item = got.get("item")
            if item:
                asyncio.create_task(self._handle(item))

    async def _handle(self, item: dict) -> None:
        started = time.monotonic()
        msg_id = item.get("message_id", "")
        kind = item.get("kind")
        tool = item.get("tool") or ""
        args = item.get("args") or {}
        run_id = str(item.get("run_id") or args.get("run_id") or "")
        if tool == "deliver" and run_id:
            args = {**args, "_run": run_id}  # local memory is kept per run (ids repeat across runs)
        reply: dict[str, Any] = {"message_id": msg_id}
        try:
            if kind in ("call", "health"):
                if tool in SLOW_TOOLS:
                    await self._call("endpoint_inbox_ack", {"message_id": msg_id})
                if tool in FAST_TOOLS:
                    reply["output"] = self.door.call(tool, args)  # local, milliseconds
                else:
                    # Run the tool off the event loop so pollers keep polling.
                    reply["output"] = await asyncio.to_thread(self.door.call, tool, args)
            elif kind == "webhook":
                await self._call("endpoint_inbox_ack", {"message_id": msg_id})  # may call the world: slow
                reply["output"] = await asyncio.to_thread(
                    self.door.webhook,
                    str(item.get("webhook_id") or msg_id), str(item.get("type") or ""), item.get("body"),
                    run_id,
                )
            elif kind == "probe":
                reply["output"] = {"status": 200, "body": {"ok": True, "service": "harness"}}
            else:
                reply["error"] = {"code": "unknown_kind", "message": f"kind={kind}"}
        except ToolError as e:
            reply["error"] = {"code": e.code, "message": e.message[:500]}
        except Exception as e:  # never crash the waiter on one bad order
            log(f"error handling {kind}/{tool}: {type(e).__name__}: {e}")
            reply["error"] = {"code": "internal_error", "message": str(e)[:500]}

        status = "not sent"
        for attempt in range(4):  # the line may be reconnecting: try again on the new one
            try:
                res = await self._call("endpoint_reply", reply)
                status = res.get("status")
                break
            except Exception as e:
                status = f"reply failed: {type(e).__name__}: {e}"
                await asyncio.sleep(3)
        ms = int((time.monotonic() - started) * 1000)
        ids = {k: args.get(k) for k in ("order_id", "request_id", "kind") if args.get(k)}
        log(f"{kind}/{tool or item.get('type', '')} {ids} -> {status} in {ms} ms")


def main() -> None:
    from .orders import OrderWorker

    from .halden.desk import Desk

    door = FrontDoor(Store())
    door.desk = Desk(door.store)
    door.deploy.health = door.health  # blue-green taste test by each product's own app
    worker = RelayWorker(door, OrderWorker(door))
    log(f"harness starting (state in {Path(STATE_DIR).name}/)")
    try:
        asyncio.run(worker.run_forever())
    except KeyboardInterrupt:
        log("harness stopped by user (Ctrl+C)")
