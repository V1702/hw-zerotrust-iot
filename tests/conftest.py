"""Pytest fixtures shared across all test suites."""
import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest
import numpy as np

# --------------------------------------------------------------------------- #
# R2 item 0: the gateway creates no CA. Every suite that reaches the gateway
# singletons (``gateway.api.dependencies``) therefore needs a hierarchy to bind.
# One ephemeral two-level lab PKI per test session, in the repo's own layout
# (deployment/lab_pki.py), is pointed at BEFORE any singleton is built. Skipped
# when the environment already names a CA (the Docker harnesses do).
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# The deployed host arms ZT_ALERT_WEBHOOK_URL (a real pager). Unless a run opts
# in with ZT_TEST_LIVE_WEBHOOK=1, the suite never inherits it: an alert built by
# a test is delivered to the dev-fallback log, not POSTed over the network.
# Tests that need a destination set their own (a local AlertReceiver).
# --------------------------------------------------------------------------- #
# C-07: manual PKI tools log to logs/pki_lifecycle.log (operational evidence); a suite
# run must never write there, and must never wait for or launch Docker Desktop.
os.environ.setdefault("ZT_PKI_LOG", os.path.join(tempfile.gettempdir(), "ztiot-test-pki_lifecycle.log"))
os.environ.setdefault("ZT_DOCKER_WAIT_S", "0")

if os.environ.get("ZT_TEST_LIVE_WEBHOOK") != "1":
    os.environ.pop("ZT_ALERT_WEBHOOK_URL", None)


def host_only_skip_reason(env, root):
    """Why `host_only` tests are skipped here, or None to run them. C-01: a cloud
    runner (ZT_CI=1) has no deployed host. C-34: a worktree has no git-ignored
    certs/intermediate.crt, so the launcher and preflight tests cannot pass in it;
    Nightly Docker (ZT_DOCKER_STACK=1) brings its own CA and still runs them."""
    if env.get("ZT_CI") == "1":
        return "skipped in CI"
    if env.get("ZT_DOCKER_STACK") != "1" and not (root / "certs" / "intermediate.crt").is_file():
        return "not the deployed checkout: certs/intermediate.crt absent"
    return None


def pytest_collection_modifyitems(config, items):
    """`quiet_host` tests failed full-suite runs under load (evidence in the
    marker's pytest.ini entry): skipped with the reason shown unless
    ZT_QUIET_HOST=1, so an unmeasured bar never reads as a passing one. Phase
    gates run the suite once with ZT_QUIET_HOST=1 on a quiet host."""
    why = host_only_skip_reason(os.environ, Path(__file__).resolve().parent.parent)
    if why:
        for item in items:
            m = item.get_closest_marker("host_only")
            if m:
                item.add_marker(pytest.mark.skip(reason=f"host_only ({why}): {m.args[0]}"))
    if os.environ.get("ZT_QUIET_HOST") == "1":
        return
    skip = pytest.mark.skip(reason="load-sensitive wall-clock bar: quiet host only (ZT_QUIET_HOST=1, run alone)")
    for item in items:
        if "quiet_host" in item.keywords:
            item.add_marker(skip)


if "ZT_CA_CERT_PATH" not in os.environ:
    from deployment.lab_pki import build_hierarchy
    _LAB = Path(tempfile.mkdtemp(prefix="ztiot-test-pki-"))
    atexit.register(shutil.rmtree, _LAB, ignore_errors=True)
    _paths = build_hierarchy(_LAB)
    os.environ.update({
        "ZT_CA_CERT_PATH": str(_paths["intermediate"]),
        "ZT_CA_CHAIN_PATH": str(_paths["chain"]),
        "ZT_CA_LEDGER_PATH": str(_paths["ledger"]),
    })
    # R2 Step 4: start-up never imports a key file. The suite provisions its
    # in-process sim token ONCE, the way deployment/ca/ca.sh import-once does
    # for the real token, by wrapping the KeyManager singleton.
    import functools
    import gateway.api.dependencies as _deps
    _orig_km = _deps.get_key_manager

    @functools.lru_cache(maxsize=1)
    def _provisioned_key_manager():
        from core.zerotrust.ca_signer import CA_HSM_LABEL, import_ca_key_once
        km = _orig_km()
        if km.hsm.find_key(CA_HSM_LABEL) is None:
            import_ca_key_once(km.hsm, _paths["intermediate_key"].read_bytes())
        return km

    _deps.get_key_manager = _provisioned_key_manager


@pytest.fixture(scope="session")
def throwaway_pki(tmp_path_factory):
    """A real, ephemeral, NON-development PKI (§2.7 P2).

    Session-scoped because minting RSA keys is the expensive part and the
    material is immutable. Nothing is revoked in this one — tests that need a
    revoked leaf mint their own via ``build_test_pki(..., revoked=(...))``, so
    that "revocation is enforced" is never confused with "this PKI happens to
    have a revoked cert in it".

    Its root subject deliberately does not match ``DEV_ROOT_MARKERS``, so
    handshakes built on it survive ``ZT_PKI_STRICT=1``.
    """
    from tests.pki_factory import build_test_pki
    return build_test_pki(tmp_path_factory.mktemp("throwaway_pki"))


@pytest.fixture(scope="session")
def hsm():
    from hw_sim.hsm_sim import PKCS11Bridge
    bridge = PKCS11Bridge(pin="123456")
    bridge.C_Initialize()
    bridge.C_OpenSession(0)
    bridge.C_Login(1, "123456")
    yield bridge
    bridge.C_Finalize()


@pytest.fixture(scope="session")
def puf_engine():
    from core.hsm.puf_engine import PUFEngine
    engine = PUFEngine("test_device_001")
    engine.enroll()
    return engine


@pytest.fixture(scope="session")
def policy_engine():
    from core.zerotrust.policy_engine import PolicyEngine
    return PolicyEngine()


@pytest.fixture(scope="session")
def identity_manager():
    """The gateway's own IdentityManager (the one the routes use)."""
    from gateway.api.dependencies import get_identity_manager
    return get_identity_manager()


@pytest.fixture(scope="session")
def stack():
    """Real R2 helpers bound to the gateway singletons (tests/r2_support.py)."""
    from tests.r2_support import gateway_stack
    return gateway_stack()


@pytest.fixture
def rig(tmp_path):
    """A self-contained R2 stack on its own lab PKI with a manual clock."""
    from tests.r2_support import Rig
    return Rig(tmp_path)


@pytest.fixture
def sample_trace():
    rng = np.random.default_rng(42)
    return rng.normal(1.2, 0.3, 10000).astype(np.float32)


@pytest.fixture
def attack_trace():
    """Power trace with Hamming-weight correlated spikes (simulates DPA)."""
    rng = np.random.default_rng(99)
    base = rng.normal(1.2, 0.3, 10000).astype(np.float32)
    # inject 16 correlated spikes (one per AES byte)
    for i in range(16):
        idx = 1000 + i * 500
        base[idx:idx+100] += rng.normal(8.0, 0.5, 100)
    return base


@pytest.fixture
def feature_extractor():
    from core.sidechannel.feature_extractor import FeatureExtractor
    return FeatureExtractor()
