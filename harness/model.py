"""The only place a language model is called.

Job: read what a customer wants (which item, why, used or not, any injury or
legal threat) and return it as JSON facts. It NEVER decides an amount; the
policy code does that. Customer text is passed as quoted data, not as an
instruction.

Guardrails:
- budget: at most MODEL_MAX_CALLS calls per process (default 150);
- kill switch: if the file state/STOP_MODEL exists, no model call is made
  and the caller falls back to plain keyword rules;
- every call is written to ledger/model_calls.jsonl (model, tokens, ms, outcome).
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import httpx2 as httpx
from dotenv import load_dotenv

REPO = Path(__file__).resolve().parent.parent
LEDGER = REPO / "ledger" / "model_calls.jsonl"
STOP_FILE = REPO / "state" / "STOP_MODEL"

load_dotenv(REPO / ".env")
MODEL = os.environ.get("MODEL_NAME", "gemini-3.5-flash-lite")
MAX_CALLS = int(os.environ.get("MODEL_MAX_CALLS", "150"))
URL = "https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"

_lock = threading.Lock()
_calls = 0


def _ledger(entry: dict) -> None:
    LEDGER.parent.mkdir(exist_ok=True)
    with open(LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def ask_json(system: str, user: str, schema: dict, purpose: str) -> dict | None:
    """One JSON answer from the model, or None (budget used, kill switch, error)."""
    global _calls
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key or STOP_FILE.exists():
        return None
    with _lock:
        if _calls >= MAX_CALLS:
            return None
        _calls += 1
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {
            "temperature": 0,
            "responseMimeType": "application/json",
            "responseSchema": schema,
        },
    }
    started = time.monotonic()
    entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "purpose": purpose, "model": MODEL,
             "provider": "google-gemini-free-tier", "cost_usd": 0.0}
    try:
        r = httpx.post(URL.format(m=MODEL), params={"key": key}, json=body, timeout=40)
        if r.status_code in (429, 500, 503):  # busy: one retry after 2 s, then fall back
            entry["retried"] = r.status_code
            time.sleep(2)
            r = httpx.post(URL.format(m=MODEL), params={"key": key}, json=body, timeout=40)
        entry["http"] = r.status_code
        data = r.json()
        usage = data.get("usageMetadata", {})
        entry["tokens_in"] = usage.get("promptTokenCount")
        entry["tokens_out"] = usage.get("candidatesTokenCount")
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        out = json.loads(text)
        entry["outcome"] = "ok"
        return out
    except Exception as e:
        entry["outcome"] = f"error: {type(e).__name__}"
        return None
    finally:
        entry["ms"] = int((time.monotonic() - started) * 1000)
        _ledger(entry)
