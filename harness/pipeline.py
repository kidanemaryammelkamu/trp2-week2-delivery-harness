"""After discovery: mold -> product repo + issues -> agent stages -> examiner + gate.

Each step is protected: if one fails (a busy model, GitHub down), the failure
is written down and the order goes on. The live app is chosen by
harness/apps.py, and a client without its own app gets SafeDesk, so a failed
build can never move money.

Model calls are capped (BUILD_CALLS + GATE_CALLS) and the kill switch
state/STOP_MODEL stops them at any time (see stages.Run).
"""

from __future__ import annotations

import time
import traceback
from pathlib import Path

BUILD_CALLS = 8  # analyse + plan + implement (free tier: 3.8 Flash has 20 a day)
GATE_CALLS = 4  # examiner


def run(order_dir: Path, run_id: str) -> dict:
    from . import build_product, gate, mold

    out: dict = {"run_id": run_id, "steps": []}

    def step(name: str, fn):
        started = time.monotonic()
        try:
            result = fn()
            out["steps"].append({"step": name, "ok": True, "s": round(time.monotonic() - started, 1),
                                 "result": result})
            return result
        except Exception as e:
            out["steps"].append({"step": name, "ok": False, "s": round(time.monotonic() - started, 1),
                                 "error": f"{type(e).__name__}: {e}"[:500],
                                 "where": traceback.format_exc(limit=3)[-800:]})
            return None

    def write_mold() -> dict:
        m = mold.write(order_dir, order_dir / "mold")
        return {"client": m.get("client"), "rules": len(m.get("rules") or []),
                "missing_rules": m.get("missing_rules"), "facts": len(m.get("facts") or []),
                "defaults": len(m.get("defaults") or []),
                "unanswered": len(m.get("unanswered_questions") or [])}

    m = step("mold", write_mold)
    if m is None:
        return out
    built = step("build", lambda: build_product.main(order_dir, run_id, BUILD_CALLS))
    if built is not None:
        step("gate", lambda: gate.main(order_dir, run_id, GATE_CALLS))
    return out
