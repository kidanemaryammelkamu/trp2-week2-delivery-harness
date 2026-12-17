"""Examiner, hidden checks, gate and mutation testing.

Restaurant picture: the examiner is the food inspector. It writes a secret
test list from the recipe (the mold). The cooks never see it. The gate is the
door: a dish leaves the kitchen only if it passes every test. Mutation testing
spoils a dish on purpose to prove the inspector notices.

Where the checks live: checks/<product>/ in the HARNESS repo. They are never
written to the product repo and never put in a builder prompt; the builders
are API calls that only see what stages.py sends them (mold + interface).

The examiner sees the mold and the interface's field NAMES only, not the
builders' examples or code, so its checks are independent.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from harness import stages

REPO = Path(__file__).resolve().parent.parent
CHECKS_ROOT = REPO / "checks"
MONEY_RUNS = 3  # money checks run 3 times: pass^3

EXAMINE_SYS = (
    "You are an examiner. You did NOT write the app and will never see its code. From the client's "
    "mold, write hidden acceptance checks for the function decide(case) -> dict. Reply with JSON: "
    "{\"checks\": [{\"id\": \"C1\", \"rule\": \"R2\", \"why\": str, \"input\": {field: value}, "
    "\"expect\": {\"action\": str, \"amount_cents\": int, \"rules_include\": [rule ids]}}]}. "
    "Use only the input field names given. Money is integer cents; compute amounts exactly from the "
    "mold's rules and round half up once. Write 12 to 16 checks: at least one per rule, plus edge "
    "cases (window boundaries, an amount exactly at a limit, earlier refunds, fees). Leave a key out of "
    "expect if the mold does not fix it. Never invent a rule or a number that is not in the mold."
)


def neutral(value):
    """The 'nothing special' value of a field, from the type of an example value."""
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return 0
    if isinstance(value, list):
        return []
    return ""


def normalise_checks(raw: dict, interface: dict) -> list[dict]:
    """Keep only well-formed checks that use the interface's fields; fill missing fields neutrally."""
    fields = list((interface.get("input_fields") or {}).keys())
    sample = {}
    for e in interface.get("examples") or []:
        for k, v in (e.get("input") or {}).items():
            sample.setdefault(k, v)
    out, n = [], 0
    for c in (raw or {}).get("checks", []):
        if not isinstance(c, dict) or not isinstance(c.get("input"), dict) or not isinstance(c.get("expect"), dict):
            continue
        if any(k not in fields for k in c["input"]):
            continue  # a field the app does not know: the check would test nothing real
        exp = {k: v for k, v in c["expect"].items() if k in ("action", "amount_cents", "rules_include")}
        if not exp:
            continue
        n += 1
        full = {f: neutral(sample.get(f, False)) for f in fields}
        full.update(c["input"])
        out.append({"id": f"C{n}", "rule": c.get("rule"), "why": c.get("why", ""), "input": full,
                    "expect": exp, "money": int(exp.get("amount_cents") or 0) > 0})
    return out


def examine(run: stages.Run, mold: dict, interface: dict, issue: int | None) -> tuple[list[dict], dict]:
    slim = {"client": mold.get("client"), "rules": mold.get("rules", []), "defaults": mold.get("defaults", []),
            "facts": mold.get("facts", []),
            "input_fields": interface.get("input_fields", {}), "output_fields": interface.get("output_fields", {})}
    raw, entry = run.ask("examine", EXAMINE_SYS, json.dumps(slim, ensure_ascii=False), issue, [])
    return normalise_checks(raw, interface), entry


RUNNER = r"""
import json, sys
sys.path.insert(0, '.')
from app.policy import decide
checks, runs = json.loads(sys.stdin.read()), int(sys.argv[1])
out = []
for c in checks:
    k = runs if c.get('money') else 1
    ok_all, got = True, None
    for _ in range(k):
        try:
            got = decide(dict(c['input']))
            e = c['expect']
            ok = True
            if 'action' in e: ok &= got.get('action') == e['action']
            if 'amount_cents' in e: ok &= got.get('amount_cents') == e['amount_cents']
            if 'rules_include' in e: ok &= set(e['rules_include']) <= set(got.get('rules') or [])
        except Exception as x:
            ok, got = False, {'error': repr(x)[:200]}
        ok_all &= bool(ok)
    out.append({'id': c['id'], 'rule': c.get('rule'), 'passed': ok_all, 'runs': k, 'got': got})
print(json.dumps(out))
"""


def run_checks(product_dir: Path, checks: list[dict], runs: int = MONEY_RUNS) -> list[dict]:
    """Run the hidden checks in a separate process; the checks travel on stdin, not as a file in the repo."""
    r = subprocess.run([sys.executable, "-I", "-c", RUNNER, str(runs)], cwd=product_dir,
                       input=json.dumps(checks), capture_output=True, text=True, timeout=120)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        err = (r.stderr or "no output")[-300:]
        return [{"id": c["id"], "rule": c.get("rule"), "passed": False, "runs": 0, "got": {"error": err}}
                for c in checks]


# ---------- mutation testing: planted bugs ----------

MUTATIONS = [
    (r"<=", "<"), (r">=", ">"), (r"(?<![<>=!])<(?![=<])", "<="), (r"(?<![<>=!-])>(?![=>])", ">="),
    (r"==", "!="), (r" \+ ", " - "), (r" - ", " + "), (r"\bTrue\b", "False"), (r"\band\b", "or"),
]


def mutants(source: str, limit: int = 15) -> list[dict]:
    """Small one-place changes to the code, each a planted bug."""
    out = []
    lines = source.splitlines()
    for i, line in enumerate(lines):
        s = line.strip()
        if not s or s.startswith(("#", "def ", "import ", "from ", '"""', "'")):
            continue
        for pat, rep in MUTATIONS:
            m = re.search(pat, line)
            if m:
                new = line[:m.start()] + rep + line[m.end():]
                out.append({"line": i + 1, "original": s, "mutated": new.strip(),
                            "source": "\n".join(lines[:i] + [new] + lines[i + 1:])})
                break
        for m in re.finditer(r"(?<![\w.])(\d{2,})(?![\w.])", line):  # change a constant like 30 -> 31
            v = int(m.group(1))
            new = line[:m.start()] + str(v + 1) + line[m.end():]
            out.append({"line": i + 1, "original": s, "mutated": new.strip(),
                        "source": "\n".join(lines[:i] + [new] + lines[i + 1:])})
            break
    # spread the picks over the file instead of only the first lines
    if len(out) > limit:
        step = len(out) / limit
        out = [out[int(j * step)] for j in range(limit)]
    return out


def mutation_test(product_dir: Path, checks: list[dict]) -> dict:
    src_path = product_dir / "app" / "policy.py"
    source = src_path.read_text(encoding="utf-8")
    results = []
    for n, mu in enumerate(mutants(source), 1):
        with tempfile.TemporaryDirectory() as t:
            shutil.copytree(product_dir / "app", Path(t) / "app")
            (Path(t) / "app" / "policy.py").write_text(mu["source"], encoding="utf-8")
            got = run_checks(Path(t), checks, runs=1)
        caught = [g["id"] for g in got if not g["passed"]]
        results.append({"mutant": f"M{n}", "line": mu["line"], "original": mu["original"],
                        "mutated": mu["mutated"], "caught": bool(caught), "caught_by": caught})
    killed = sum(r["caught"] for r in results)
    return {"mutants": len(results), "caught": killed, "results": results}


# ---------- the gate ----------

def gate(run: stages.Run, product_dir: Path, product: str, version: str, commit: str | None,
         checks: list[dict], examiner_model: str | None, issue: int | None) -> dict:
    started = time.monotonic()
    results = run_checks(product_dir, checks)
    baseline_ok = [r for r in results if r["passed"]]
    passed = len(baseline_ok)
    released = bool(checks) and passed == len(checks)
    # Only checks that pass on the real code can judge a mutant.
    live = [c for c in checks if c["id"] in {r["id"] for r in baseline_ok}]
    mutation = mutation_test(product_dir, live) if live else {"mutants": 0, "caught": 0, "results": []}
    independent = examiner_model not in stages.BUILDER_MODELS
    out_dir = CHECKS_ROOT / product / version
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "checks.json").write_text(json.dumps(checks, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "gate.json").write_text(json.dumps({
        "product": product, "version": version, "commit": commit, "run_id": run.run_id,
        "examiner_model": examiner_model, "examiner_is_not_a_builder_model": independent,
        "money_runs": MONEY_RUNS, "passed": passed, "total": len(checks), "released": released,
        "results": results}, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "mutations.json").write_text(json.dumps(mutation, indent=2, ensure_ascii=False), encoding="utf-8")
    run.write({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "run_id": run.run_id, "product": product,
               "stage": "gate", "harness": "plain-python", "model": None, "issue": issue,
               "route_reason": "the gate runs hidden checks; no model", "tokens_in": 0, "tokens_out": 0,
               "cost_usd": 0.0, "ms": int((time.monotonic() - started) * 1000),
               "outcome": f"{'released' if released else 'blocked'}: {passed}/{len(checks)} hidden checks, "
                          f"mutants caught {mutation['caught']}/{mutation['mutants']}",
               "commit": commit, "version": version})
    return {"released": released, "passed": passed, "total": len(checks),
            "failed": [r for r in results if not r["passed"]],
            "mutants": mutation["mutants"], "mutants_caught": mutation["caught"],
            "examiner_independent": independent, "saved_to": out_dir.as_posix()}


def main(order_dir: Path, run_id: str, max_calls: int = 4) -> dict:
    from harness import mold as mold_mod
    from harness import product_repo as pr
    m = mold_mod.build(order_dir)
    product = pr.slug(m["client"])
    product_dir = pr.workdir() / "products" / product
    interface = json.loads((product_dir / "INTERFACE.json").read_text(encoding="utf-8"))
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=product_dir,
                            capture_output=True, text=True).stdout.strip() or None
    run = stages.Run(run_id=run_id, product=product, budget=max_calls)
    checks, entry = examine(run, m, interface, None)
    out = gate(run, product_dir, product, m["mold_version"], commit, checks, entry.get("model"), None)
    out["examiner_model"] = entry.get("model")
    out["model_calls"] = run.calls
    return out


if __name__ == "__main__":
    # python -m harness.gate <order_dir> <run_id>
    print(json.dumps(main(Path(sys.argv[1]), sys.argv[2]), indent=2))
