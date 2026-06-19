"""Pytest fixtures shared across all test suites."""
import pytest
import numpy as np
from unittest.mock import MagicMock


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
    from core.zerotrust.identity_manager import IdentityManager
    return IdentityManager()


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
