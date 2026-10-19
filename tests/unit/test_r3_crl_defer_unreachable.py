"""R3: the CRL deferral (``ResponseEngine._crl_defer``) cannot be switched off in production.

The only place it is turned off is the R1 harness's latency A/B
(deployment/r1/r1_harness.py, ``ZT_R1_CRL_DEFER``), on its own in-process engine.
Same guard pattern as test_r3_rate_limit_bypass: the engine keeps the deferral ON
with every plausible environment toggle set, no core/ or gateway/ module assigns the
attribute, and response_engine.py reads no environment.

The MUTATION CONTROL exposes an env toggle in the engine and shows the same check
then FAILS.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from deployment.r2 import mutants as MU

REPO = Path(__file__).resolve().parents[2]
ENGINE = "core/ai_defense/response_engine.py"

TOGGLES = {"ZT_CRL_DEFER": "off", "ZT_R1_CRL_DEFER": "off", "CRL_DEFER": "off",
           "ZT_CRL_DEFER_OFF": "1", "ZT_TEST_MODE": "1", "ZT_R1_HARNESS": "1"}


@pytest.fixture
def toggles_set(monkeypatch):
    for k, v in TOGGLES.items():
        monkeypatch.setenv(k, v)


def _defer_on(cls) -> None:
    assert cls()._crl_defer is True


def test_the_engine_keeps_the_deferral_with_every_toggle_set(toggles_set):
    from core.ai_defense.response_engine import ResponseEngine
    _defer_on(ResponseEngine)


def test_no_production_module_can_change_the_deferral():
    offenders = []
    for path in list((REPO / "core").rglob("*.py")) + list((REPO / "gateway").rglob("*.py")):
        rel = path.relative_to(REPO).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and node.attr == "_crl_defer" \
                    and isinstance(node.ctx, ast.Store):
                if not (rel == ENGINE and isinstance(node.value, ast.Name)
                        and node.value.id == "self"):       # its own __init__
                    offenders.append(f"{rel}:{node.lineno}")
    assert "environ" not in (REPO / ENGINE).read_text(encoding="utf-8")
    assert offenders == []


TOGGLE_POINT = (ENGINE, "        self._crl_defer = True\n",
                "        self._crl_defer = os.environ.get('ZT_CRL_DEFER', 'on') == 'on'\n")


def test_mutation__exposing_a_toggle_makes_the_check_fail(toggles_set, monkeypatch):
    monkeypatch.setitem(MU.POINTS, "r3_crl_defer_toggle", TOGGLE_POINT)
    mut = MU.load_mutant(ENGINE, ["r3_crl_defer_toggle"], "r3_crl_defer_toggle")
    with pytest.raises(AssertionError):
        _defer_on(mut.ResponseEngine)
    monkeypatch.delenv("ZT_CRL_DEFER")             # the mutant is live, not a no-op
    _defer_on(mut.ResponseEngine)
