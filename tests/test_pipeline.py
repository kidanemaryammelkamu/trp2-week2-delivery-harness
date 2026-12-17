"""Pipeline: each step protected; a failed build never stops the order, and the gate needs a build."""

import shutil
import tempfile
from pathlib import Path

import harness.build_product as build_product
import harness.gate as gate
from harness import pipeline

REPO = Path(__file__).resolve().parent.parent
HALDEN = REPO / "conversations" / "halden-run2" / "halden-order-1"


def copy_order():
    tmp = Path(tempfile.mkdtemp())
    order_dir = tmp / "order"
    shutil.copytree(HALDEN, order_dir)
    return tmp, order_dir


def test_failed_build_is_recorded_and_gate_is_skipped():
    tmp, order_dir = copy_order()
    real_build, real_gate = build_product.main, gate.main
    gate_called = []

    def busy(*a):
        raise RuntimeError("every model busy")

    build_product.main, gate.main = busy, lambda *a: gate_called.append(a)
    try:
        out = pipeline.run(order_dir, "test-run")
    finally:
        build_product.main, gate.main = real_build, real_gate
    steps = {s["step"]: s for s in out["steps"]}
    assert steps["mold"]["ok"] and steps["mold"]["result"]["rules"] == 8
    assert not steps["build"]["ok"] and "every model busy" in steps["build"]["error"]
    assert "gate" not in steps and gate_called == []
    assert (order_dir / "mold" / "mold.json").exists() or any((order_dir / "mold").iterdir())
    shutil.rmtree(tmp, ignore_errors=True)


def test_build_then_gate_with_call_caps():
    tmp, order_dir = copy_order()
    real_build, real_gate = build_product.main, gate.main
    seen = {}
    build_product.main = lambda d, r, n: seen.update(build=n) or {"commit": "abc"}
    gate.main = lambda d, r, n: seen.update(gate=n) or {"released": False}
    try:
        out = pipeline.run(order_dir, "test-run")
    finally:
        build_product.main, gate.main = real_build, real_gate
    assert [s["step"] for s in out["steps"]] == ["mold", "build", "gate"]
    assert seen == {"build": pipeline.BUILD_CALLS, "gate": pipeline.GATE_CALLS}
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            n += 1
    print(f"pipeline: {n} passed")
