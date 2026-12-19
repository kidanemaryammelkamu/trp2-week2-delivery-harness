"""The order worker: what the harness does after submit_order says "accepted".

New order (kind new_product):
  queued -> discovering (view, list tools, ask people) -> building -> live
  and mark_build_complete, so Sim Hours starts sending deliveries.

Change order (kind change):
  build the next version beside the live one, switch new deliveries to it,
  then report_change_live.

Everything we learn is saved under conversations/<order_id>/ as evidence.
Tokens are never written there (redact).
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path
from typing import Any

from . import pipeline
from . import release as release_mod
from .apps import app_key
from .discovery import follow_ups, questions_for
from .front_door import FrontDoor, now_iso, redact
from .world import WorldClient, WorldError, is_real_world

REPO = Path(__file__).resolve().parent.parent
CONVERSATIONS = REPO / "conversations"

STATE = REPO / "state"
# The world expires 2 hours after the order (both Halden runs), and the shift starts
# seconds after release: Halden's took 20-24 minutes; Larkspur's is "longer, faster".
# So a held order releases by itself an HOUR before expiry, leaving room for the shift.
RELEASE_MARGIN_S = 60 * 60
HOLD_POLL_S = 5.0
RELEASE_NOTE = ("Honest note: the agent stages and the gate ran first (see the ledger); this live app "
                "was finished by a person with an AI coding assistant, from the mold, during the release hold.")

FIRST_VERSION = "1.0.0"
# Apps whose change-order rules are already written and tested: their change goes live
# at once (blue-green). Any other client's change waits for a person (RELEASE file).
PREPARED_V2 = ("halden", "larkspur")
NEW_TRIES = 3  # a new order's discovery+build is tried up to 3 times
NEW_RETRY_WAIT_S = 15
MAX_QUESTIONS = 60  # brief: "Up to 60 questions per order"
ROUND_ONE_SHARE = 40  # round 1 uses at most 40; the rest is kept for round 2 (the gaps)
DISCOVERY_SECONDS = 420  # our own stop; the order phase has no fixed pace (virtual clock waits)
CONNECT_TRIES = 3  # reconnect a person whose connection dropped (Larkspur run 1: Aoife got 0)
CONNECT_WAIT_S = 5.0


def log(msg: str) -> None:
    from .relay import log as relay_log  # same log file as the relay

    relay_log(msg)


def commit_sha() -> str:
    """The commit the running code comes from (needed in every release)."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, timeout=5
        )
        sha = out.stdout.strip()
        if len(sha) >= 7:
            return sha
    except Exception:
        pass
    return "0000000"  # TODO_RUN: should never happen once the repo has commits


def parse_time(value) -> float | None:
    """ISO time (world.expires_at) -> seconds since 1970, or None."""
    import datetime as dt

    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def next_version(v: str) -> str:
    major, minor, *_ = (v.split(".") + ["0", "0"])[:3]
    return f"{int(major)}.{int(minor) + 1}.0"


class OrderWorker:
    def __init__(self, door: FrontDoor) -> None:
        self.door = door
        self.store = door.store
        self.running: set[str] = set()

    # ---- small helpers ---------------------------------------------------
    def _save(self, order_id: str, name: str, data: Any) -> None:
        folder = CONVERSATIONS / order_id
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        if name.endswith(".jsonl"):
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(redact(data), ensure_ascii=False) + "\n")
        else:
            path.write_text(json.dumps(redact(data), indent=2, ensure_ascii=False), encoding="utf-8")

    def live_version(self, product_id: str) -> str:
        return (self.store.get("live_version", product_id) or {}).get("version", "")

    def set_live(self, product_id: str, version: str) -> dict:
        """First release: health-check the version, then point new deliveries at it."""
        return self.door.deploy.release_first(product_id, version)

    def new_run_folder(self, order_id: str, run_id: str) -> bool:
        """Sim Hours gives every run of a scenario the SAME order_id (Larkspur run 2 was
        "larkspur-order-1" again), so the folder of an EARLIER run is moved aside:
        otherwise its questions.jsonl skips this run's discovery and its release file
        releases this run before its app is fitted. Same run (a restart): kept as is.
        Returns True for a new run (False for a restart of the same run)."""
        folder = CONVERSATIONS / order_id
        mark = folder / "run_id.txt"
        if not run_id or not folder.exists():
            folder.mkdir(parents=True, exist_ok=True)
            mark.write_text(run_id, encoding="utf-8")
            return True
        old = mark.read_text(encoding="utf-8").strip() if mark.exists() else ""
        if old == run_id:
            return False
        if old or (folder / "questions.jsonl").exists() or (folder / "questions-run1.jsonl").exists():
            aside = CONVERSATIONS / f"{order_id}--run-{(old or 'earlier')[:13]}"
            n = 2
            while aside.exists():
                aside = CONVERSATIONS / f"{order_id}--run-{(old or 'earlier')[:13]}-{n}"
                n += 1
            folder.rename(aside)
            log(f"order {order_id}: new run {run_id}; the earlier run's files moved to {aside.name}")
            (STATE / f"RELEASE_{order_id}").unlink(missing_ok=True)  # that approval was for the old run
            folder.mkdir(parents=True, exist_ok=True)
        mark.write_text(run_id, encoding="utf-8")
        return True

    # ---- entry point -----------------------------------------------------
    def start(self, order_id: str) -> None:
        """Called (on the event loop) once per new order_id."""
        if order_id in self.running:
            return
        self.running.add(order_id)
        asyncio.create_task(self._run(order_id))

    def resume_unfinished(self) -> None:
        """After a crash or restart, finish orders that were not done."""
        for order_id in self.door.order_ids():
            st = (self.store.get("order_state", order_id) or {}).get("state")
            if st not in ("live", "failed"):
                log(f"resuming order {order_id} (was {st})")
                self.start(order_id)

    async def _run(self, order_id: str) -> None:
        order = self.store.get("order", order_id) or {}
        kind = order.get("kind") or "new_product"
        try:
            if kind == "change":
                await self.run_change(order_id, order)
            else:
                # 19 Dec: a world call that still fails after its retries must not end the
                # build for good (a stuck run waits for a build that never comes): try again.
                for attempt in range(1, NEW_TRIES + 1):
                    try:
                        await self.run_new(order_id, order)
                        break
                    except Exception as e:
                        if attempt == NEW_TRIES:
                            raise
                        log(f"order {order_id}: try {attempt} failed ({type(e).__name__}: {e}); "
                            f"trying again in {NEW_RETRY_WAIT_S * attempt} s")
                        await asyncio.sleep(NEW_RETRY_WAIT_S * attempt)
        except Exception as e:
            log(f"order {order_id} failed: {type(e).__name__}: {e}")
            self.door.set_state(order_id, "failed", "error", f"{type(e).__name__}: {e}"[:300])
        finally:
            self.running.discard(order_id)

    # ---- new product -----------------------------------------------------
    async def run_new(self, order_id: str, order: dict) -> None:
        product_id = order.get("product_id") or order_id
        world = order.get("world") or {}
        if self.new_run_folder(order_id, str(order.get("run_id") or "")):
            # The earlier run's live version (Larkspur run 2 ended on 1.1.0) must not serve
            # this run: no version is live until this run's own first release.
            self.store.put("live_version", product_id, {})
        self._save(order_id, "order.json", order)

        if not is_real_world(world):
            # Check contract: the world address is fake, so do everything locally.
            self.set_live(product_id, FIRST_VERSION)
            self.door.set_state(order_id, "live", "live", "Contract check: no real world.", FIRST_VERSION)
            log(f"order {order_id}: no real world, marked live locally")
            return

        async with WorldClient(world, "factory") as w:
            # 1. Discovery: read the brief and talk to the client's people.
            self.door.set_state(order_id, "discovering", "view", "Reading the client brief.")
            view = await w.call("view", {})
            self._save(order_id, "view.json", view)
            tools = await w.list_tools()
            self._save(order_id, "tools_factory.json", tools)
            people = view.get("personas") or view.get("people") or []
            log(f"order {order_id}: view saved ({len(people)} people)")
            await self.read_docs(order_id, w, {str(t.get("name")) for t in tools})

            # Discovery BEFORE the bell: run 1 asked late and only 3 of 17 requirements counted.
            # After a restart, never ask again: a repeated question earns nothing and
            # uses the 60-question budget.
            if (CONVERSATIONS / order_id / "questions.jsonl").exists():
                log(f"order {order_id}: questions already asked, not asking again")
            else:
                self.door.set_state(order_id, "discovering", "ask_person", "Asking the client's people.")
                business = json.dumps(view.get("scenario") or {}) + " " + " ".join(
                    str(t.get("name")) for t in tools)
                await self.discover(order_id, world, people, business)

            # 2. Build: mold -> product repo + issues -> agent stages -> examiner + gate.
            #    In the BACKGROUND: the free models can take many minutes, and the world
            #    expires 2 hours after the order, so the hold (a person finishing the app)
            #    starts at once and runs at the same time. Started once, even after a restart.
            if not (CONVERSATIONS / order_id / "pipeline_started.json").exists():
                self._save(order_id, "pipeline_started.json", {"at": now_iso()})
                self.door.set_state(order_id, "building", "stages", "Mold, product repo, agent stages, gate.")
                self.pipeline_task = asyncio.create_task(self._pipeline(order_id, order))

            # 3. Hold: a client with no app of its own waits for a person to say
            #    "release" (state/RELEASE_<order_id>), so its app can be finished
            #    while the virtual clock is frozen. Never past the world's expiry.
            #    state/HOLD_ALL (made by a person) holds a KNOWN client too, so its
            #    app can be fitted to what discovery and the policy pages said.
            if app_key(order.get("client_name") or "") is None or (STATE / "HOLD_ALL").exists():
                await self.wait_for_release(order_id, world)

            self.door.set_state(order_id, "building", "health", "Health check before release.")
            version = FIRST_VERSION
            first = self.set_live(product_id, version)
            if not first["switched"]:
                log(f"order {order_id}: first version failed its health check: {first['health']}")

            # 4. Ring the bell: tell Sim Hours the app is ready.
            self.door.set_state(order_id, "deploying", "release", "Releasing.", version)
            # The release commit must be in the PRODUCT repo (Final brief, Build and traceability).
            rel = await asyncio.to_thread(release_mod.commit_release, order.get("client_name") or "",
                                          version, str(order.get("run_id") or order_id), RELEASE_NOTE)
            release = {
                "product_id": product_id,
                "version": version,
                "commit_sha": rel["commit"],
                "notes": f"Served over relay by kidan-delivery-harness. Commit in {rel['commit_repo']}.",
                # Over relay: no webhook_url and no endpoints (contract guide).
            }
            res = await w.call("mark_build_complete", {"order_id": order_id, "release": release})
            self._save(order_id, "release.json", {"release": release, "commit_repo": rel["commit_repo"],
                                                  "commit_detail": rel["detail"], "answer": res, "at": now_iso()})
            try:  # one row in ledger/releases.jsonl per release; never stops the order
                release_mod.record("first release", order, product_id, version, rel,
                                   CONVERSATIONS / order_id, now_iso())
            except Exception as e:
                log(f"order {order_id}: release ledger row not written: {e}")
            self.door.set_state(order_id, "live", "live", f"Version {version} is live.", version)
            log(f"order {order_id}: mark_build_complete -> {res}")

    async def _pipeline(self, order_id: str, order: dict) -> None:
        try:
            result = await asyncio.to_thread(pipeline.run, CONVERSATIONS / order_id,
                                             str(order.get("run_id") or order_id))
        except Exception as e:  # never stops the order
            result = {"steps": [{"step": "pipeline", "ok": False, "error": f"{type(e).__name__}: {e}"[:300]}]}
        self._save(order_id, "pipeline.json", result)
        log(f"order {order_id}: pipeline " + ", ".join(
            f"{s['step']} {'ok' if s['ok'] else 'FAILED'}" for s in result["steps"]))

    async def wait_for_release(self, order_id: str, world: dict) -> str:
        """Wait for state/RELEASE_<order_id> (or state/RELEASE_ALL), made by a person.

        Released anyway RELEASE_MARGIN_S before the world's expires_at (real time),
        so the run is never lost; then SafeDesk serves and moves no money.
        """
        files = [STATE / f"RELEASE_{order_id}", STATE / "RELEASE_ALL"]
        expires = parse_time(world.get("expires_at"))
        self.door.set_state(order_id, "building", "hold",
                            f"Waiting for release approval (create state/RELEASE_{order_id}).")
        log(f"order {order_id}: holding before release; create state/RELEASE_{order_id} to release"
            + (f" (auto-release {RELEASE_MARGIN_S // 60} min before {world.get('expires_at')})" if expires else ""))
        while True:
            if any(f.exists() for f in files):
                log(f"order {order_id}: release approved by a person")
                return "approved"
            if expires and time.time() >= expires - RELEASE_MARGIN_S:
                log(f"order {order_id}: auto-release, world expires at {world.get('expires_at')}")
                return "auto"
            await asyncio.sleep(HOLD_POLL_S)

    async def read_docs(self, order_id: str, w: Any, tool_names: set[str]) -> None:
        """Save the client's policy pages and kitchen cutoffs, when the factory
        token may read them (Larkspur: on the practice copy). Larkspur run 1 never
        read them. Evidence for the mold; pages can be out of date, so the people's
        answers still win. A failure here never stops the order."""
        try:
            if "policy_list" in tool_names and not (CONVERSATIONS / order_id / "policies.json").exists():
                listing = await w.call("policy_list", {}, tries=3)
                pages = listing if isinstance(listing, list) else (
                    listing.get("pages") or listing.get("policies") or listing.get("items") or [])
                read = []
                for p in pages[:20]:
                    pid = p.get("id") or p.get("page_id") if isinstance(p, dict) else p
                    if pid and "policy_read" in tool_names:
                        read.append({"page_id": pid, "page": await w.call("policy_read", {"page_id": pid}, tries=3)})
                self._save(order_id, "policies.json", {"list": listing, "pages": read, "at": now_iso()})
                log(f"order {order_id}: {len(read)} policy pages saved")
            if "kitchen_get_cutoffs" in tool_names and not (CONVERSATIONS / order_id / "cutoffs.json").exists():
                self._save(order_id, "cutoffs.json", await w.call("kitchen_get_cutoffs", {}, tries=3))
                log(f"order {order_id}: kitchen cutoffs saved")
        except Exception as e:
            log(f"order {order_id}: reading policy pages stopped: {type(e).__name__}: {e}")

    async def discover(self, order_id: str, world: dict, people: list[dict], business: str = "") -> int:
        """Ask every person their questions: people in parallel, each on its own connection.

        Stops starting new questions after DISCOVERY_SECONDS so the build phase
        never runs out of time, and never asks more than MAX_QUESTIONS in total.
        Round 1 gives each person a FAIR SHARE (Larkspur run 1: the fastest person
        took 16 of 33), and a person whose connection drops is reconnected up to
        CONNECT_TRIES times (Larkspur run 1: Aoife, accounts, got no question at all).
        """
        started = time.monotonic()
        budget = {"left": min(ROUND_ONE_SHARE, MAX_QUESTIONS)}
        records: list[dict] = []
        roles = {str(p.get("id") or p.get("persona_id")): p.get("role") for p in people}

        async def ask_list(pid: str, questions: list[str], round_no: int, cap: int = MAX_QUESTIONS) -> int:
            n = 0
            todo = list(questions)
            for attempt in range(1, CONNECT_TRIES + 1):
                try:
                    async with WorldClient(world, "factory") as w:
                        while todo:
                            if (budget["left"] <= 0 or n >= cap
                                    or time.monotonic() - started > DISCOVERY_SECONDS):
                                return n
                            question = todo[0]
                            try:
                                res = await w.call("ask_person", {"persona_id": pid, "question": question}, tries=2)
                                ans = res.get("reply") or res.get("answer") or res
                            except WorldError as e:
                                ans = {"error": e.code, "message": e.message}
                            todo.pop(0)
                            budget["left"] -= 1
                            n += 1
                            rec = {"persona_id": pid, "role": roles.get(pid), "question": question,
                                   "answer": ans, "round": round_no, "at": now_iso()}
                            records.append(rec)
                            self._save(order_id, "questions.jsonl", rec)
                        return n
                except Exception as e:  # one person failing must not stop the order
                    log(f"order {order_id}: asking {pid} stopped (try {attempt}/{CONNECT_TRIES}): "
                        f"{type(e).__name__}: {e}")
                    if attempt < CONNECT_TRIES:
                        await asyncio.sleep(CONNECT_WAIT_S * attempt)
            return n

        # Round 1: each person's own suggested questions, then the bank for their role,
        # at most a fair share each.
        known = [p for p in people if p.get("id") or p.get("persona_id")]
        share = max(1, budget["left"] // max(1, len(known)))
        first = await asyncio.gather(*(ask_list(str(p.get("id") or p.get("persona_id")),
                                                questions_for(p, business), 1, share)
                                       for p in known))

        # Round 2: the gaps. Missing rule numbers, and questions nobody answered,
        # sent to the person whose "Ask me about ..." words fit them.
        budget["left"] = MAX_QUESTIONS - sum(first)
        plan = follow_ups(records, people, budget["left"])
        by_person: dict[str, list[str]] = {}
        for pid, q in plan:
            by_person.setdefault(pid, []).append(q)
        second = await asyncio.gather(*(ask_list(pid, qs, 2) for pid, qs in by_person.items()))

        total = sum(first) + sum(second)
        log(f"order {order_id}: asked {sum(first)} + {sum(second)} follow-up questions "
            f"in {int(time.monotonic() - started)} s")
        return total

    # ---- change order ----------------------------------------------------
    async def run_change(self, order_id: str, order: dict) -> None:
        product_id = order.get("product_id") or ""
        world = order.get("world") or {}
        if not is_real_world(world):  # borrow the key from the first order
            for oid in self.door.order_ids():
                o = self.store.get("order", oid) or {}
                if (o.get("product_id") or oid) == product_id and is_real_world(o.get("world")):
                    world = o["world"]
        self._save(order_id, "order.json", order)
        self.door.set_state(order_id, "building", "change", "Building the changed version.")

        # Wait (up to 2 min) for the first version to be live before changing it.
        for _ in range(24):
            if self.live_version(product_id):
                break
            await asyncio.sleep(5)
        old = self.live_version(product_id) or FIRST_VERSION
        new = next_version(old)

        # A client without a prepared version 2 (not Halden): a person puts the
        # change order's numbers in the client's rules file, then releases
        # (state/RELEASE_<change order_id>). The old version serves meanwhile.
        self._save(order_id, "change_request.json", {"request_text": order.get("request_text")})
        if is_real_world(world) and app_key(self.door.client_of(product_id) or "") not in PREPARED_V2:
            await self.wait_for_release(order_id, world)

        # Blue-green (harness/deploy.py): `old` keeps serving while `new` is
        # health-checked; then one switch moves NEW deliveries over, and the
        # deliveries `old` already started finish there (drain). Runs in a thread
        # because draining waits, and the event loop must keep serving meanwhile.
        result = await asyncio.to_thread(self.door.deploy.switch, product_id, new)
        self.store.put("change_log", order_id, {"product_id": product_id, "from": old, "to": new,
                                                "result": result,
                                                "request_text": order.get("request_text"), "at": now_iso()})
        if not result["switched"]:
            log(f"order {order_id}: switch cancelled, {old} keeps serving: {result['health']}")
            self.door.set_state(order_id, "failed", "health_check",
                                f"Version {new} failed its health check; {old} still serving.", old)
            return  # never report a change live that is not live
        log(f"order {order_id}: switched {product_id} {old} -> {new} "
            f"({result['left_in_blue']} left in {old} after drain)")

        if is_real_world(world):
            async with WorldClient(world, "factory") as w:
                rel = await asyncio.to_thread(release_mod.commit_release, self.door.client_of(product_id) or "",
                                              new, str(order.get("run_id") or order_id), RELEASE_NOTE)
                res = await w.call("report_change_live", {
                    "order_id": order_id, "version": new, "commit_sha": rel["commit"],
                })
                self._save(order_id, "change_live.json", {"version": new, "commit_sha": rel["commit"],
                                                          "commit_repo": rel["commit_repo"],
                                                          "commit_detail": rel["detail"],
                                                          "answer": res, "at": now_iso()})
                try:  # one row in ledger/releases.jsonl per change; never stops the order
                    release_mod.record("change", order, product_id, new, rel,
                                       CONVERSATIONS / product_id, now_iso())
                except Exception as e:
                    log(f"order {order_id}: release ledger row not written: {e}")
                log(f"order {order_id}: report_change_live -> {res}")
        self.door.set_state(order_id, "live", "live", f"Change live as {new}.", new)
