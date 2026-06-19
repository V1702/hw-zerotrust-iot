"""FastAPI dependency injection."""
from functools import lru_cache
from core.zerotrust.policy_engine import PolicyEngine
from core.zerotrust.identity_manager import IdentityManager


@lru_cache(maxsize=1)
def get_policy_engine() -> PolicyEngine:
    return PolicyEngine()


@lru_cache(maxsize=1)
def get_identity_manager() -> IdentityManager:
    return IdentityManager()
