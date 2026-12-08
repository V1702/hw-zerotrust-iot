"""§2.7 P1 — one trust anchor, honoured by every site that loads one.

Before this, three call sites resolved the PKI independently:

  * ``gateway.startup.uvicorn_tls_kwargs()`` read ``GATEWAY_CA``/``_CERT``/
    ``_KEY`` and never called ``assert_pki_is_production_grade``;
  * ``gateway.mqtt_broker.broker_config.MQTTBrokerConfig`` hard-coded the same
    three ``certs/`` literals with **no** env override at all;
  * ``core.zerotrust.mtls_config.MTLSConfig`` took whatever it was handed, and
    was the only one that honoured ``ZT_PKI_STRICT``.

So ``ZT_PKI_STRICT=1`` broke ``hw_sim`` mTLS while uvicorn kept serving HTTPS
on the dev root (the "split posture"), and a correct ``GATEWAY_CA`` moved the
listener but not the broker. Both are asserted against here.

The two properties that matter, and that this file exists to pin:

  1. **Unset ⇒ byte-identical to pre-§2.7 behaviour.** A refactor of the trust
     anchor that quietly changed the default paths would be a live regression.
  2. **Set ⇒ every consumer follows.** One variable, three consumers.
"""
import os
import ssl

import pytest

from core.zerotrust.mtls_config import (
    DEFAULT_GATEWAY_CERT, DEFAULT_GATEWAY_KEY, DEFAULT_TRUST_ANCHOR,
    DevelopmentPKIInProductionError, PKI_CRL_ENV, PKI_STRICT_ENV,
    resolve_trust_anchor)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CA_CHAIN = os.path.join(REPO_ROOT, "certs", "ca-chain.crt")

ANCHOR_VARS = ("GATEWAY_CA", "GATEWAY_CERT", "GATEWAY_KEY")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Every test starts from 'nothing configured'."""
    for var in (*ANCHOR_VARS, PKI_STRICT_ENV, PKI_CRL_ENV):
        monkeypatch.delenv(var, raising=False)


# --------------------------------------------------------------------------- #
# 1. Unset is byte-identical to what the three call sites used before
# --------------------------------------------------------------------------- #
def test_unset_resolves_to_the_historic_literals():
    assert resolve_trust_anchor() == {
        "ca": "certs/ca-chain.crt",
        "cert": "certs/gateway.crt",
        "key": "certs/gateway.key",
        "crl": None,
    }


def test_the_defaults_are_the_literals_the_call_sites_hard_coded():
    """Pinned separately from the dict above: these constants are what makes
    'unset changes nothing' true, so they are part of the contract."""
    assert DEFAULT_TRUST_ANCHOR == "certs/ca-chain.crt"
    assert DEFAULT_GATEWAY_CERT == "certs/gateway.crt"
    assert DEFAULT_GATEWAY_KEY == "certs/gateway.key"


def test_uvicorn_kwargs_unset_are_exactly_the_pre_2_7_dict():
    """The literal dict uvicorn_tls_kwargs() returned before §2.7, including
    CERT_OPTIONAL -- which this item deliberately did NOT change."""
    from gateway.startup import uvicorn_tls_kwargs

    assert uvicorn_tls_kwargs() == {
        "ssl_certfile": "certs/gateway.crt",
        "ssl_keyfile": "certs/gateway.key",
        "ssl_ca_certs": "certs/ca-chain.crt",
        "ssl_cert_reqs": ssl.CERT_OPTIONAL,
    }


def test_broker_config_unset_is_exactly_the_pre_2_7_literals():
    from gateway.mqtt_broker.broker_config import MQTTBrokerConfig

    cfg = MQTTBrokerConfig()
    assert cfg.ca_chain == "certs/ca-chain.crt"
    assert cfg.server_cert == "certs/gateway.crt"
    assert cfg.server_key == "certs/gateway.key"


# --------------------------------------------------------------------------- #
# 2. Set ⇒ every consumer follows the same variable
# --------------------------------------------------------------------------- #
def test_gateway_ca_moves_the_resolver(monkeypatch):
    monkeypatch.setenv("GATEWAY_CA", "/opt/pki/prod-chain.crt")
    monkeypatch.setenv("GATEWAY_CERT", "/opt/pki/gw.crt")
    monkeypatch.setenv("GATEWAY_KEY", "/opt/pki/gw.key")
    assert resolve_trust_anchor() == {
        "ca": "/opt/pki/prod-chain.crt",
        "cert": "/opt/pki/gw.crt",
        "key": "/opt/pki/gw.key",
        "crl": None,
    }


def test_gateway_ca_moves_the_uvicorn_listener(monkeypatch):
    from gateway.startup import uvicorn_tls_kwargs

    monkeypatch.setenv("GATEWAY_CA", "/opt/pki/prod-chain.crt")
    monkeypatch.setenv("GATEWAY_CERT", "/opt/pki/gw.crt")
    monkeypatch.setenv("GATEWAY_KEY", "/opt/pki/gw.key")
    kwargs = uvicorn_tls_kwargs()
    assert kwargs["ssl_ca_certs"] == "/opt/pki/prod-chain.crt"
    assert kwargs["ssl_certfile"] == "/opt/pki/gw.crt"
    assert kwargs["ssl_keyfile"] == "/opt/pki/gw.key"


def test_gateway_ca_moves_the_mqtt_broker(monkeypatch):
    """The regression this task exists for: the broker had no override, so a
    correctly-configured production anchor left MQTT on the dev root."""
    from gateway.mqtt_broker.broker_config import MQTTBrokerConfig

    monkeypatch.setenv("GATEWAY_CA", "/opt/pki/prod-chain.crt")
    monkeypatch.setenv("GATEWAY_CERT", "/opt/pki/gw.crt")
    monkeypatch.setenv("GATEWAY_KEY", "/opt/pki/gw.key")
    cfg = MQTTBrokerConfig()
    assert cfg.ca_chain == "/opt/pki/prod-chain.crt"
    assert cfg.server_cert == "/opt/pki/gw.crt"
    assert cfg.server_key == "/opt/pki/gw.key"


def test_explicitly_passed_broker_paths_still_win(monkeypatch):
    """default_factory must not override a caller's explicit argument."""
    from gateway.mqtt_broker.broker_config import MQTTBrokerConfig

    monkeypatch.setenv("GATEWAY_CA", "/opt/pki/prod-chain.crt")
    cfg = MQTTBrokerConfig(ca_chain="explicit/chain.crt")
    assert cfg.ca_chain == "explicit/chain.crt"


def test_the_broker_resolves_per_instance_not_at_import(monkeypatch):
    """A class-level default would freeze at import time, which is before the
    suite (or an operator) sets the variable."""
    from gateway.mqtt_broker.broker_config import MQTTBrokerConfig

    assert MQTTBrokerConfig().ca_chain == "certs/ca-chain.crt"
    monkeypatch.setenv("GATEWAY_CA", "/opt/pki/late.crt")
    assert MQTTBrokerConfig().ca_chain == "/opt/pki/late.crt"


# --------------------------------------------------------------------------- #
# 3. The split posture: strict mode reaches the listener now
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(not os.path.exists(CA_CHAIN), reason="dev PKI not generated")
def test_strict_mode_refuses_to_serve_https_on_the_dev_root(monkeypatch):
    """THE split-posture regression test.

    Before §2.7 this call returned a perfectly good kwargs dict under
    ZT_PKI_STRICT=1 and uvicorn served the dev root, while hw_sim mTLS raised.
    The gateway must now refuse to start."""
    from gateway.startup import uvicorn_tls_kwargs

    monkeypatch.setenv("GATEWAY_CA", CA_CHAIN)
    monkeypatch.setenv(PKI_STRICT_ENV, "1")
    with pytest.raises(DevelopmentPKIInProductionError):
        uvicorn_tls_kwargs()


@pytest.mark.skipif(not os.path.exists(CA_CHAIN), reason="dev PKI not generated")
def test_strict_mode_refuses_the_broker_context_on_the_dev_root(monkeypatch):
    from gateway.mqtt_broker.broker_config import MQTTBrokerConfig, _tls_context

    monkeypatch.setenv(PKI_STRICT_ENV, "1")
    cfg = MQTTBrokerConfig(
        ca_chain=CA_CHAIN,
        server_cert=os.path.join(REPO_ROOT, "certs", "gateway.crt"),
        server_key=os.path.join(REPO_ROOT, "certs", "gateway.key"))
    with pytest.raises(DevelopmentPKIInProductionError):
        _tls_context(cfg)


def test_strict_mode_does_not_break_the_no_pki_plaintext_fallback(monkeypatch, tmp_path):
    """Strict mode refuses the WRONG anchor; it must not turn 'no PKI on this
    host' into a crash, or CI without certs/ would stop working."""
    from gateway.mqtt_broker.broker_config import MQTTBrokerConfig, _tls_context

    monkeypatch.setenv(PKI_STRICT_ENV, "1")
    cfg = MQTTBrokerConfig(ca_chain=str(tmp_path / "absent.crt"),
                           server_cert=str(tmp_path / "absent.crt"),
                           server_key=str(tmp_path / "absent.key"))
    assert _tls_context(cfg) is None


@pytest.mark.skipif(not os.path.exists(CA_CHAIN), reason="dev PKI not generated")
def test_strict_unset_still_serves_the_dev_root(monkeypatch):
    """Rollback is unsetting one variable, and it must be complete."""
    from gateway.startup import uvicorn_tls_kwargs

    monkeypatch.setenv("GATEWAY_CA", CA_CHAIN)
    assert uvicorn_tls_kwargs()["ssl_ca_certs"] == CA_CHAIN


# --------------------------------------------------------------------------- #
# 4. The CERT_OPTIONAL finding, pinned as a fact rather than a claim
# --------------------------------------------------------------------------- #
def test_client_cert_identity_comes_from_the_handshake_never_the_header():
    """§2.7 P1 pinned the OLD fact: the only consumer of client-certificate identity read
    the X-Client-Cert-CN *header*, which any client can set. C-20 (R7) replaced it, and
    this test pins the NEW fact in both halves so it cannot rot back:

    1. no gateway code reads the header as a value (it may still be NAMED in a comment);
    2. the handshake certificate reaches the app only through gateway/api/peer_cert.py,
       the one module allowed to touch the TLS object.
    """
    import re
    gateway = os.path.join(REPO_ROOT, "gateway")
    reads_header = re.compile(r"""headers(\.get\(|\[)\s*["']X-Client-Cert-CN["']""", re.I)
    touches_tls = ("getpeercert", "ssl_object", 'scope["transport"]', "get_extra_info")
    for root, _, files in os.walk(gateway):
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            src = open(path, encoding="utf-8").read()
            rel = os.path.relpath(path, REPO_ROOT).replace(os.sep, "/")
            assert not reads_header.search(src), (
                f"{rel} reads the X-Client-Cert-CN header: a client can set it")
            if rel != "gateway/api/peer_cert.py":
                for needle in touches_tls:
                    assert needle not in src, (
                        f"{needle!r} in {rel}: only gateway/api/peer_cert.py may touch the "
                        "TLS object")
    main = open(os.path.join(gateway, "api", "main.py"), encoding="utf-8").read()
    assert "peer_cert_der(request)" in main and "peer_cn(" in main


def test_the_cert_reqs_comment_no_longer_claims_route_level_mtls():
    """The false claim was a trailing comment on the ssl_cert_reqs line. It is
    now quoted a few lines above, as history, and explicitly labelled FALSE --
    so the test targets the assertion position, not the words. A bare
    'phrase not in file' check would fail on the correction itself."""
    startup = open(os.path.join(REPO_ROOT, "gateway", "startup.py"),
                   encoding="utf-8").read()
    assert "CERT_OPTIONAL" in startup
    for line in startup.splitlines():
        if "ssl_cert_reqs" in line:
            assert "mTLS required on device routes" not in line, line
    # and where the phrase does survive, it is marked as the corrected claim
    assert "was FALSE" in startup
