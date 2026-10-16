"""R3 step 4: the nonce issuance-limit bypass is unreachable in production.

The only bypass that exists is the R2 harness poking the private attribute
``NonceStore._rate_max`` on its own in-process gateway (deployment/r2/r2_harness.py,
deployment/r2/nonce_flood_e2e.py). These tests show the production wiring
(``gateway.api.dependencies.get_nonce_store``, the one factory every route uses,
under the production SCHR config) builds a store with the limit in force no matter
what the environment says, and that no production module can change it.

The MUTATION CONTROL exposes the toggle (the factory reads an env var into
``rate_max``) and shows the same check then FAILS, so the check can fail.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from core.zerotrust.nonce_store import ISSUE_RATE_MAX, NonceRateLimited
from deployment.r2 import mutants as MU

REPO = Path(__file__).resolve().parents[2]
DEPS = "gateway/api/dependencies.py"

# names anyone might reach for to switch the limit off; none may have an effect
TOGGLES = {
    "ZT_NONCE_RATE_MAX": "1000000000", "ZT_NONCE_RATE_LIMIT": "0",
    "ZT_NONCE_RATE_BYPASS": "1", "ZT_RATE_LIMIT_BYPASS": "1",
    "ZT_DISABLE_RATE_LIMIT": "1", "ZT_TEST_MODE": "1", "ZT_R2_HARNESS": "1",
    "NONCE_RATE_MAX": "1000000000",
}


def _limit_holds(factory) -> None:
    """``factory()`` -> a NonceStore; a fresh bucket issues exactly ISSUE_RATE_MAX
    inside the window and refuses the next."""
    store = factory()
    issued = 0
    with pytest.raises(NonceRateLimited):
        for _ in range(ISSUE_RATE_MAX + 1):
            store.issue("r3-bypass-probe", "schr")
            issued += 1
    assert issued == ISSUE_RATE_MAX == 20


def _production_factory(mod):
    def make():
        mod.get_nonce_store.cache_clear()
        return mod.get_nonce_store()
    return make


@pytest.fixture
def toggles_set(monkeypatch):
    monkeypatch.setenv("ZT_HSM_BACKEND", "sim")
    for k, v in TOGGLES.items():
        monkeypatch.setenv(k, v)


def test_the_production_factory_keeps_the_limit_with_every_toggle_set(toggles_set):
    import gateway.api.dependencies as deps
    try:
        _limit_holds(_production_factory(deps))
    finally:
        deps.get_nonce_store.cache_clear()


def test_no_production_module_can_change_the_limit():
    """Outside nonce_store.py itself, nothing in core/ or gateway/ assigns
    ``_rate_max`` or passes ``rate_max``/``rate_window_s`` to NonceStore, and
    nonce_store.py reads no environment."""
    offenders = []
    for path in list((REPO / "core").rglob("*.py")) + list((REPO / "gateway").rglob("*.py")):
        rel = path.relative_to(REPO).as_posix()
        if rel == "core/zerotrust/nonce_store.py":     # its own __init__ sets them
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ("_rate_max", "_rate_window_s") \
                    and isinstance(node.ctx, ast.Store):
                offenders.append(f"{rel}:{node.lineno} assigns {node.attr}")
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "NonceStore":
                for kw in node.keywords:
                    if kw.arg in ("rate_max", "rate_window_s") or kw.arg is None:
                        offenders.append(f"{rel}:{node.lineno} NonceStore({kw.arg}=...)")
                if len(node.args) > 3:
                    offenders.append(f"{rel}:{node.lineno} NonceStore positional rate args")
    assert "environ" not in (REPO / "core/zerotrust/nonce_store.py").read_text(encoding="utf-8")
    assert offenders == []


TOGGLE_POINT = (
    DEPS,
    "    return NonceStore(get_key_manager().hsm.get_random, cfg.nonce_ttl_s,\n"
    "                      cfg.nonce_max_outstanding)",
    "    import os\n"
    "    return NonceStore(get_key_manager().hsm.get_random, cfg.nonce_ttl_s,\n"
    "                      cfg.nonce_max_outstanding,\n"
    "                      rate_max=int(os.environ.get('ZT_NONCE_RATE_MAX', 20)))",
)


def test_mutation__exposing_the_toggle_makes_the_check_fail(toggles_set, monkeypatch):
    monkeypatch.setitem(MU.POINTS, "deps_rate_toggle", TOGGLE_POINT)
    mut = MU.load_mutant(DEPS, ["deps_rate_toggle"], "r3_rate_toggle")
    with pytest.raises(pytest.fail.Exception):     # "DID NOT RAISE NonceRateLimited"
        _limit_holds(_production_factory(mut))
    # and the mutant is live, not a no-op: with the toggle unset it is the real limit
    monkeypatch.delenv("ZT_NONCE_RATE_MAX")
    _limit_holds(_production_factory(mut))
