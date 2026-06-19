"""End-to-end integration tests — exercise the zero-trust auth + segmentation flow."""
import pytest


@pytest.mark.integration
@pytest.mark.slow
def test_device_auth_flow(hsm, puf_engine, identity_manager, policy_engine):
    from core.zerotrust.auth_engine import AuthEngine
    from core.zerotrust.micro_seg import MicroSegmentation

    seg = MicroSegmentation()
    auth = AuthEngine(hsm, puf_engine, policy_engine, identity_manager=identity_manager)
    device_id = "dev_e2e_001"

    # Step 1: issue a device certificate from the CA.
    cert_pem, _ = identity_manager.issue_device_cert(device_id)

    # Step 2: authenticate (cert verified by the identity manager, PUF + challenge).
    challenge = auth.issue_challenge(device_id)
    token = auth.authenticate_device(
        device_id, cert_pem,
        challenge_response=__import__("hashlib").sha256(challenge).digest(),
        puf_response=b"\x01" * 32)
    assert token is not None
    assert token.trust_level in ("hardware", "software")

    # Step 3: validate the issued JWT.
    claims = auth.validate_token(token.token)
    assert claims is not None and claims["sub"] == device_id

    # Step 4: continuous verification holds for a fresh session.
    assert auth.enforce_continuous_verification(device_id) is True

    # Step 5: place the device into a network segment.
    seg.assign_device(device_id, "segment_sensor")
    assert seg.get_device_segment(device_id).id == "segment_sensor"
    assert seg.apply_segmentation_rules(device_id) is True

    # Step 6: a policy decision for an allowed sensor action.
    decision = policy_engine.evaluate(
        "sensor_e2e", "publish:sensors/e2e/temperature", {"trust_level": "hardware"})
    assert decision["allow"] is True
