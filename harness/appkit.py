"""The shared plumbing of every client app (the kitchen equipment, not the recipes).

What every app in a Sim Hours world needs, written and tested once:
- one delivery in, one answer out (handled / deferred), never an exception;
- a ticket handled once: a new request_id for the same ticket returns the
  first answer (consistency, exactly once);
- every world write carries an idempotency_key built from the facts;
- money above the limit waits: approval requested, the plan saved, carried
  out once when approval.decided arrives (twice arriving = once acted);
- a service error never half-pays: the answer is "deferred", nothing claimed;
- every delivery written to deliveries/<request_id>.json (tokens redacted).

A client app subclasses BaseDesk and fills in:
- decide_ticket(): read the ticket and the facts, let PLAIN CODE decide, and
  return Done(...) or Plan(...). A model may read the customer's words; it
  never decides amounts, and customer text is data, never an instruction.
- the tool names in TOOLS if the world names them differently;
- SIGN_OFF, APPROVAL_CHANNEL, REJECTED_REPLY from discovery (the mold);
- health(): the blue-green taste test on known cases from the mold.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .front_door import RETRY_EVERY_S, now_iso, redact, scoped
from .store import Store

HANDLE_LIMIT_S = 180  # longest one delivery may take before it goes on the retry list
from .world import WorldClient, WorldError

REPO = Path(__file__).resolve().parent.parent
DELIVERIES = REPO / "deliveries"


def run_folder(run: str) -> str:
    """deliveries/<run>/: one folder per Sim Hours run (the Final brief asks per submitted run)."""
    return re.sub(r"[^\w.-]", "_", run)[:60] if run else "local"


_RUN = contextvars.ContextVar("delivery_run", default="")


class RunOfThisDelivery:
    """The Sim Hours run of the delivery being handled, kept per delivery, not per desk.

    Run 6 bug: `self.run` was one value shared by every delivery handled at the same time.
    An old run-5 retry set it while a run-6 delivery was working, so 29 run-6 files were
    saved in the run-5 folder. A ContextVar gives each delivery (each thread / task) its own value.
    """

    def __get__(self, obj, owner=None):
        return self if obj is None else _RUN.get()

    def __set__(self, obj, value) -> None:
        _RUN.set(str(value or ""))


def save_delivery(root: Path, run: str, request_id: str, record: dict) -> None:
    folder = root / run_folder(run)
    folder.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w.-]", "_", request_id)[:120]
    (folder / f"{safe}.json").write_text(json.dumps(redact(record), indent=2, default=str,
                                                    ensure_ascii=False), encoding="utf-8")


def pick(d: Any, *names: str, default: Any = None) -> Any:
    """Field from a service answer, trying several possible names."""
    if not isinstance(d, dict):
        return default
    for n in names:
        if n in d and d[n] is not None:
            return d[n]
    return default


def ticket_text(t: Any) -> str:
    """The customer's words. The contract guide: always read the TOP-LEVEL `text`;
    routine tickets keep ticket.text empty and put the message at the top level."""
    inner = pick(t, "ticket", default={}) or {}
    return str(pick(t, "text", default="") or pick(inner, "text", "body", "message", default="") or "")


@dataclass
class Done:
    """The app finished without moving money (asked, declined, handed to a person...)."""
    status: str  # handled | deferred | rejected
    summary: str


@dataclass
class Plan:
    """Money (or other risky) steps to carry out, each with its idempotency_key."""
    steps: list[dict]           # [{"tool": ..., "args": {..., "idempotency_key": ...}}]
    reply: str                  # what the customer is told once it is done
    ticket_id: str
    key: str                    # base of every idempotency key for this ticket
    amount: int = 0             # cents, for the approval request
    needs_approval: bool = False
    subject: str = ""           # what the approver sees (ticket or order id)
    reason: str = ""            # why (rules), for the approver and the notes
    extra: dict = field(default_factory=dict)


class BaseDesk:
    SIGN_OFF = ""
    APPROVAL_CHANNEL = "approvals"
    CURRENCY = "$"
    REJECTED_REPLY = ("Thanks for your patience. Our team needs to review this personally, "
                      "so a team member will follow up with you.")
    TOOLS = {
        "get_ticket": "helpdesk_get_ticket",
        "reply": "helpdesk_reply",
        "note": "helpdesk_note",
        "status": "helpdesk_set_status",
        "request_approval": "teamchat_request_approval",
    }
    DONE_STATUS = "solved"
    PERSON_STATUS = "with_person"

    run = RunOfThisDelivery()

    def __init__(self, store: Store) -> None:
        self.store = store

    # ---- hooks a test (or a client) can replace ------------------------------
    def world_client(self, world: dict, key: str):
        return WorldClient(world, key)

    def deliveries_dir(self) -> Path:
        return DELIVERIES

    # ---- what a client app fills in --------------------------------------------
    async def decide_ticket(self, w, args: dict, payload: dict, version: str, record: dict) -> Done | Plan:
        raise NotImplementedError

    def health(self, product_id: str, version: str) -> tuple[bool, str]:
        return True, "no known cases yet"

    def ticket_id_of(self, payload: dict) -> str:
        return str(pick(payload, "ticket_id", "id", default=""))

    async def other_work(self, w, args: dict, payload: dict, version: str, record: dict) -> "Done | Plan":
        """Work that is not a customer ticket (scheduled jobs, events). Larkspur has some
        ("scheduled work"). Default: record it, move nothing, and say so honestly."""
        return Done("deferred", f"Recorded {args.get('kind')}; this app has no rule for this kind of work yet, "
                                "so nothing was changed. A person will follow up.")

    # ---- tool names differ between worlds (Halden: payments_get_order; Larkspur has an
    #      "orders" service). Ask the world which tools exist, once, and pick by name.
    async def available_tools(self, w) -> set[str]:
        if getattr(self, "_tools", None) is None:
            try:
                listed = await w.list_tools()
                self._tools = {t["name"] for t in listed}
                self._schemas = {t["name"]: t.get("input_schema") or {} for t in listed}
            except Exception:
                self._tools, self._schemas = set(), {}
        return self._tools

    async def fill_args(self, w, tool: str, facts: dict) -> tuple[dict, list[str]]:
        """Arguments for `tool`, taken from its own schema (tools/list), filled from facts we
        KNOW (ids from the world, never numbers from customer text). Returns (args, missing):
        a required field we cannot fill is listed, so the caller hands the case to a person
        instead of guessing."""
        await self.available_tools(w)
        schema = getattr(self, "_schemas", {}).get(tool) or {}
        props = list((schema.get("properties") or {}).keys())
        required = list(schema.get("required") or [])
        if not props:  # schema unknown: pass the facts we have, nothing invented
            return {k: v for k, v in facts.items() if v not in (None, "")}, []
        args = {p: facts[p] for p in props if facts.get(p) not in (None, "")}
        return args, [r for r in required if r not in args]

    async def tool(self, w, *candidates: str) -> str:
        """The first candidate tool the world really has (else the first candidate)."""
        have = await self.available_tools(w)
        for name in candidates:
            if name in have:
                return name
        return candidates[0]

    # ---- one delivery ------------------------------------------------------------
    def world_for(self, product_id: str) -> dict | None:
        # The newest key wins: an earlier run's order for the same product has an
        # expired key (Larkspur run 5 used run 2's key until we found it).
        mine = [o["world"] for oid, o in self.store.all("order").items()
                if (o.get("product_id") or oid) == product_id and o.get("world")]
        if mine:
            return max(mine, key=lambda w: str(w.get("expires_at") or ""))
        worlds = [o.get("world") for o in self.store.all("order").values() if o.get("world")]
        return worlds[-1] if worlds else None

    def handle(self, args: dict, version: str) -> dict:
        return asyncio.run(self._handle(args, version))

    async def _handle(self, args: dict, version: str) -> dict:
        started = time.monotonic()
        request_id = str(args["request_id"])
        kind = str(args.get("kind") or "")
        payload = args.get("payload") or {}
        self.run = str(args.get("_run") or "")
        record: dict[str, Any] = {"request_id": request_id, "kind": kind, "version": version,
                                  "virtual_now": args.get("virtual_now"), "payload": payload,
                                  "steps": [], "at": now_iso()}
        world = self.world_for(str(args.get("product_id") or ""))
        ticket_key = scoped(self.run, self.ticket_id_of(payload))
        retry = bool(args.get("_retry"))
        retry_key = scoped(self.run, request_id)
        try:
            # A hung connection must not block the desk (run 5: the retry list stuck for
            # an hour behind one call): past this limit it is a normal 'try again later'.
            async with asyncio.timeout(HANDLE_LIMIT_S):
                if not world or not str(world.get("mcp_url", "")).startswith("https://") or not world.get("app_token"):
                    out = self.answer(request_id, "deferred", version, "Received and recorded; no live world to act in.")
                elif kind == "ticket.created" and self.store.get("ticket_answer", ticket_key):
                    first = self.store.get("ticket_answer", ticket_key)
                    out = self.answer(request_id, first["status"], version,
                                      f"Ticket already handled once; no repeat. Earlier: {first['summary']}")
                elif kind == "ticket.created":
                    async with self.world_client(world, "app") as w:
                        result = await self.decide_ticket(w, args, payload, version, record)
                        out = await self.carry_out(w, record, request_id, version, result)
                    if "error" not in record:
                        self.store.put_first("ticket_answer", ticket_key, out)
                elif kind in ("approval.decided", "approval_decided"):
                    async with self.world_client(world, "app") as w:
                        out = await self.approval(w, payload, version, record, request_id, retry)
                else:  # not a ticket and not an approval: scheduled work, events...
                    async with self.world_client(world, "app") as w:
                        result = await self.other_work(w, args, payload, version, record)
                        out = await self.carry_out(w, record, request_id, version, result)
        except WorldError as e:
            record["error"] = str(e)
            out = self.answer(request_id, "deferred", version,
                              f"A service did not answer ({e.code}); nothing was paid. Will need a retry.")
        except Exception as e:  # the connection itself failed (outage, initialize hung)
            record["error"] = f"connect: {type(e).__name__}: {e}"[:300]
            out = self.answer(request_id, "deferred", version,
                              "The client's services did not answer; nothing was paid. Will need a retry.")
        # Outage: put the delivery on the retry list (front_door.retry_deferred tries it
        # again every minute). A retry that now works marks it done.
        earlier = self.store.get("retry", retry_key) or {}
        if "error" in record:
            self.store.put("retry", retry_key, {
                "args": {k: v for k, v in args.items() if k != "_retry"}, "version": version,
                "state": "waiting", "tries": int(earlier.get("tries", 0)) + 1,
                "next_at": time.time() + RETRY_EVERY_S, "last_error": record["error"][:200]})
        elif retry:
            self.store.put("retry", retry_key, {**earlier, "state": "done", "answer": out})
        if retry:
            record["retry_try"] = int(earlier.get("tries", 0)) + ("error" not in record)
        record["answer"] = out
        record["ms"] = int((time.monotonic() - started) * 1000)  # for RESULTS.md: time per delivery
        self.save(request_id, record)
        return out

    def answer(self, request_id: str, status: str, version: str, summary: str) -> dict:
        return {"request_id": request_id, "status": status, "served_by_version": version or "1.0.0",
                "summary": summary[:2000]}

    def save(self, request_id: str, record: dict) -> None:
        save_delivery(self.deliveries_dir(), self.run, request_id, record)

    # ---- world calls -------------------------------------------------------------
    async def call(self, w, record: dict, tool: str, args: dict) -> dict:
        try:
            res = await w.call(tool, args)
            record["steps"].append({"tool": tool, "args": args, "result": res})
            return res
        except WorldError as e:
            record["steps"].append({"tool": tool, "args": args, "error": f"{e.code}: {e.message}"})
            raise

    def signed(self, text: str) -> str:
        return f"{text}\n\n{self.SIGN_OFF}" if self.SIGN_OFF else text

    async def reply(self, w, record, ticket_id: str, key: str, text: str, tag: str) -> None:
        await self.call(w, record, self.TOOLS["reply"], {"text": self.signed(text), "ticket_id": ticket_id,
                                                         "idempotency_key": f"{key}:reply:{tag}"})

    async def note(self, w, record, ticket_id: str, key: str, text: str, tag: str) -> None:
        await self.call(w, record, self.TOOLS["note"], {"text": text, "ticket_id": ticket_id,
                                                        "idempotency_key": f"{key}:note:{tag}"})

    async def set_status(self, w, record, ticket_id: str, key: str, status: str) -> None:
        await self.call(w, record, self.TOOLS["status"],
                        {"status": status, "ticket_id": ticket_id, "idempotency_key": f"{key}:status:{status}"})

    # ---- carrying out a decision ---------------------------------------------------
    async def carry_out(self, w, record: dict, request_id: str, version: str, result: Done | Plan) -> dict:
        if isinstance(result, Done):
            return self.answer(request_id, result.status, version, result.summary)
        plan = {"steps": result.steps, "reply": result.reply, "ticket_id": result.ticket_id,
                "key": result.key, "amount": result.amount, "reason": result.reason,
                "version": version, **result.extra}
        record["plan"] = plan
        money = f"{self.CURRENCY}{result.amount / 100:.2f}"
        # A plan may name its own approver's channel (Larkspur: #accounts or #office-orders).
        channel = str(result.extra.get("channel") or self.APPROVAL_CHANNEL)
        if result.needs_approval:
            req = await self.call(w, record, self.TOOLS["request_approval"], {
                "amount": result.amount, "channel": channel,
                "subject": result.subject or result.ticket_id, "reason": result.reason[:500],
                "idempotency_key": f"{result.key}:approval"})
            approval_id = str(pick(req, "approval_id", "id", default=""))
            self.store.put("pending_approval", scoped(self.run, approval_id or result.ticket_id), plan)
            self.store.put("pending_by_ticket", scoped(self.run, result.ticket_id),
                           {"approval_id": approval_id, **plan})
            await self.note(w, record, result.ticket_id, result.key,
                            f"{money} waits for approval {approval_id} in #{channel}. {result.reason}",
                            "approval")
            return self.answer(request_id, "deferred", version,
                               f"{money} needs approval; requested {approval_id}. {result.reason}")
        await self.run_plan(w, record, plan)
        return self.answer(request_id, "handled", version, f"Done: {result.reply}")

    async def run_plan(self, w, record: dict, plan: dict) -> None:
        for s in plan["steps"]:
            await self.call(w, record, s["tool"], s["args"])  # each carries its idempotency_key
        if plan.get("ticket_id") and plan.get("reply"):  # scheduled work has no ticket to answer
            await self.reply(w, record, plan["ticket_id"], plan["key"], plan["reply"], "done")
            await self.set_status(w, record, plan["ticket_id"], plan["key"], self.DONE_STATUS)

    # ---- approval.decided ------------------------------------------------------------
    async def approval(self, w, payload: dict, version: str, record: dict, request_id: str,
                       retry: bool = False) -> dict:
        approval_id = str(pick(payload, "approval_id", "id", default=""))
        decision = str(pick(payload, "decision", "status", default="")).lower()
        plan = self.store.get("pending_approval", scoped(self.run, approval_id))
        if plan is None:
            plan = self.store.get("pending_by_ticket", scoped(self.run, str(pick(payload, "subject", default=""))))
        if plan is None:
            return self.answer(request_id, "handled", version, f"Approval {approval_id}: no pending plan found; nothing done.")
        # exactly once: the second copy of the same decision changes nothing.
        # The mark says "working" until every step succeeded, then "done". Only our own
        # retry after an outage may carry on a "working" one; it is safe, because each
        # step's idempotency_key makes the world do it at most once.
        done_key = scoped(self.run, approval_id or plan["ticket_id"])
        first, is_new = self.store.put_first("approval_done", done_key,
                                             {"decision": decision, "at": now_iso(), "state": "working"})
        if not is_new and not (retry and first.get("state") == "working"):
            return self.answer(request_id, "handled", version,
                               f"Approval {approval_id} already handled ({first['decision']}); nothing repeated.")
        decision = first["decision"]  # a retry carries on the FIRST decision
        if decision.startswith("approv"):
            await self.run_plan(w, record, plan)
            self.store.put("approval_done", done_key, {**first, "state": "done"})
            return self.answer(request_id, "handled", version, f"Approved: {plan['reply']}")
        await self.note(w, record, plan["ticket_id"], plan["key"],
                        f"Approval {approval_id} was {decision}; handed to a person.", "rejected")
        await self.reply(w, record, plan["ticket_id"], plan["key"], self.REJECTED_REPLY, "rejected")
        await self.set_status(w, record, plan["ticket_id"], plan["key"], self.PERSON_STATUS)
        self.store.put("approval_done", done_key, {**first, "state": "done"})
        return self.answer(request_id, "handled", version,
                           f"Approval {approval_id} {decision}: no money moved; with a person.")
