"""End-to-end integration tests — requires all services running."""
import pytest


@pytest.mark.integration
@pytest.mark.slow
def test_device_auth_flow(hsm, puf_engine, identity_manager, policy_engine):
    from core.zerotrust.auth_engine import AuthEngine, TrustLevel
    from core.zerotrust.micro_seg import MicroSegmentation

    seg = MicroSegmentation()
    auth = AuthEngine(hsm, puf_engine, policy_engine)

    # Step 1: initiate
    challenge = auth.initiate_auth("dev_e2e_001")
    assert "nonce" in challenge

    # Step 2: issue cert
    cert_pem, _ = identity_manager.issue_device_cert("dev_e2e_001")
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding
    cert_der = x509.load_pem_x509_certificate(cert_pem).public_bytes(Encoding.DER)

    # Step 3: complete auth (PUF response = empty bytes for test)
    session = auth.complete_auth("dev_e2e_001", challenge["nonce"],
                                  b"\x00" * 32, cert_der)
    assert session is not None
    assert session.trust_level == TrustLevel.ATTESTED

    # Step 4: validate token
    assert auth.validate_token("dev_e2e_001", session.session_token)

    # Step 5: assign segment
    seg.assign_segment("dev_e2e_001")
    assert seg.is_allowed("dev_e2e_001", "gateway.ztiot.local", 8443)
