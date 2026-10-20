"""R3: the RTL-SIM virtual clock (vlsi/r3/host/sim_verify.VirtualClock) is unreachable in production.

verify_r3's sim stage judges each simulated SCHR frame at its SIMULATED device time (functional
freshness only). Same guard pattern as test_r3_rate_limit_bypass: the production factories build
the SCHR verifier and the nonce store on the real time.monotonic with every plausible toggle set,
and no core/ or gateway/ module names VirtualClock or passes a clock to either.

The MUTATION CONTROL lets the production factory take the virtual clock from an env toggle and
shows the same check then FAILS, so the check can fail.
"""
from __future__ import annotations

import ast
import time
from pathlib import Path

import pytest

from deployment.r2 import mutants as MU

REPO = Path(__file__).resolve().parents[2]
DEPS = "gateway/api/dependencies.py"

TOGGLES = {"ZT_SCHR_VIRTUAL_CLOCK": "1", "ZT_VIRTUAL_CLOCK": "1", "ZT_SIM_CLOCK": "1",
           "ZT_R3_SIM": "1", "ZT_TEST_MODE": "1", "R3_NONCES": "00" * 16}


@pytest.fixture
def toggles_set(monkeypatch):
    monkeypatch.setenv("ZT_HSM_BACKEND", "sim")
    for k, v in TOGGLES.items():
        monkeypatch.setenv(k, v)


def _real_clocks(mod) -> None:
    for f in (mod.get_schr_verifier, mod.get_puf_registry, mod.get_nonce_store):
        f.cache_clear()
    try:
        assert mod.get_schr_verifier()._clock is time.monotonic
        assert mod.get_nonce_store()._clock is time.monotonic
    finally:
        for f in (mod.get_schr_verifier, mod.get_puf_registry, mod.get_nonce_store):
            f.cache_clear()


def test_production_factories_use_the_real_clock_with_every_toggle_set(toggles_set):
    import gateway.api.dependencies as deps
    _real_clocks(deps)


def test_no_production_module_can_inject_a_clock():
    offenders = []
    for path in list((REPO / "core").rglob("*.py")) + list((REPO / "gateway").rglob("*.py")):
        rel = path.relative_to(REPO).as_posix()
        src = path.read_text(encoding="utf-8")
        if "VirtualClock" in src or "sim_verify" in src:
            offenders.append(f"{rel} names the RTL-SIM clock")
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Call) and \
                    getattr(node.func, "id", getattr(node.func, "attr", "")) in ("SchrVerifier", "NonceStore"):
                if any(kw.arg in ("clock", None) for kw in node.keywords):
                    offenders.append(f"{rel}:{node.lineno} passes a clock")
    assert offenders == []


TOGGLE_POINT = (
    DEPS,
    "    return SchrVerifier(get_schr_config(), get_puf_registry(), get_r2_store())",
    "    import os\n"
    "    if os.environ.get('ZT_SCHR_VIRTUAL_CLOCK'):\n"
    "        from vlsi.r3.host.sim_verify import VirtualClock\n"
    "        return SchrVerifier(get_schr_config(), get_puf_registry(), get_r2_store(),\n"
    "                            clock=VirtualClock())\n"
    "    return SchrVerifier(get_schr_config(), get_puf_registry(), get_r2_store())",
)


def test_mutation__enabling_the_virtual_clock_makes_the_check_fail(toggles_set, monkeypatch):
    monkeypatch.setitem(MU.POINTS, "r3_virtual_clock_toggle", TOGGLE_POINT)
    mut = MU.load_mutant(DEPS, ["r3_virtual_clock_toggle"], "r3_virtual_clock_toggle")
    with pytest.raises(AssertionError):
        _real_clocks(mut)
    monkeypatch.delenv("ZT_SCHR_VIRTUAL_CLOCK")          # the mutant is live, not a no-op
    _real_clocks(mut)
