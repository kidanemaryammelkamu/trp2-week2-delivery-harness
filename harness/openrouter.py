"""Backup model door: OpenRouter, used only when every Gemini model of a stage failed.

Restaurant picture: our own kitchen suppliers (Gemini free tier) come first. If they
are all closed or sold out, we buy from the market (OpenRouter) with a small
prepaid card. The card has a hard limit, and every purchase is written down.

Key: OPENROUTER_API_KEY from .env, given by 10 Academy on 18 Dec 2026
($3 a week, resets Monday 03:00 EAT). It is never printed or logged.

Guardrails:
- money cap: at most BUDGET_USD in total (default 2.50, under the $3 weekly limit),
  kept in state/openrouter_spent.json so it holds across processes and restarts;
- a call is refused if its worst-case cost would pass the cap;
- kill switch: state/STOP_MODEL stops every call (checked by stages.Run too);
- max_tokens caps each answer, so one call cannot cost much.

Prices: copied from OpenRouter's public list https://openrouter.ai/api/v1/models
on 18 Dec 2026 (USD per million tokens, input / output). When OpenRouter reports
the real cost of a call (usage.cost), that number is used instead.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPENT_FILE = REPO / "state" / "openrouter_spent.json"
URL = "https://openrouter.ai/api/v1/chat/completions"
PREFIX = "or:"  # model names in stages.ROUTES that go through this door
MAX_TOKENS = 8192
PRICES = {  # USD per million tokens (input, output), 18 Dec 2026
    "google/gemini-3.5-flash-lite": (0.30, 2.50),
    "google/gemini-3.6-flash": (0.75, 3.75),
    "deepseek/deepseek-v4.1-flash": (0.05, 0.48),
    "google/gemma-4-31b-it:free": (0.0, 0.0),
    "openai/gpt-oss-120b": (0.09, 0.36),
}
_lock = threading.Lock()


class Refused(Exception):
    """No call made: no key, kill switch, unknown model or budget reached."""


def _key() -> str:
    from dotenv import load_dotenv
    load_dotenv(REPO / ".env")
    return os.environ.get("OPENROUTER_API_KEY", "").strip()


def enabled() -> bool:
    return bool(_key())


def budget_usd() -> float:
    return float(os.environ.get("OPENROUTER_BUDGET_USD", "2.50"))


def spent_usd(path: Path | None = None) -> float:
    p = path or SPENT_FILE
    try:
        return float(json.loads(p.read_text(encoding="utf-8")).get("usd", 0.0))
    except (OSError, ValueError):
        return 0.0


def _add_spent(usd: float, path: Path | None = None) -> float:
    p = path or SPENT_FILE
    total = round(spent_usd(p) + usd, 6)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"usd": total}), encoding="utf-8")
    return total


def price_of(model: str, tokens_in: int, tokens_out: int) -> float:
    pin, pout = PRICES[model]
    return (tokens_in * pin + tokens_out * pout) / 1e6


def worst_case(model: str, system: str, user: str) -> float:
    # about 3 characters per token is on the safe (high) side for English and JSON
    return price_of(model, (len(system) + len(user)) // 3 + 1, MAX_TOKENS)


def call(model: str, system: str, user: str, post=None, stop_file: Path | None = None,
         spent_file: Path | None = None) -> tuple[str, int, int, float]:
    """One answer from an OpenRouter model: (text, tokens_in, tokens_out, cost_usd).

    Raises Refused when no call is made, stages.Busy when the model is busy.
    `post` replaces the HTTP call in tests.
    """
    from harness.stages import Busy, STOP_FILE

    if model not in PRICES:
        raise Refused(f"{model} has no checked price")
    if (stop_file or STOP_FILE).exists():
        raise Refused("kill switch state/STOP_MODEL is on")
    key = "" if post else _key()
    if not post and not key:
        raise Refused("no OPENROUTER_API_KEY")
    with _lock:
        if spent_usd(spent_file) + worst_case(model, system, user) > budget_usd():
            raise Refused(f"OpenRouter budget of ${budget_usd():.2f} would be passed")
    body = {"model": model, "temperature": 0, "max_tokens": MAX_TOKENS,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_object"}, "usage": {"include": True}}
    if post is None:
        import httpx2 as httpx

        def post(b):
            return httpx.post(URL, json=b, timeout=120, headers={"Authorization": f"Bearer {key}"})
    try:
        r = post(body)
    except Exception as e:  # timeout or network
        raise Busy(type(e).__name__)
    if r.status_code in (402, 408, 429, 500, 502, 503):
        raise Busy(f"openrouter http {r.status_code}")
    if r.status_code != 200:
        raise RuntimeError(f"openrouter http {r.status_code}: {r.text[:200]}")
    data = r.json()
    u = data.get("usage") or {}
    tin, tout = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
    cost = u.get("cost")
    cost = float(cost) if isinstance(cost, (int, float)) else price_of(model, tin, tout)
    with _lock:
        _add_spent(cost, spent_file)
    text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    return text, tin, tout, cost
