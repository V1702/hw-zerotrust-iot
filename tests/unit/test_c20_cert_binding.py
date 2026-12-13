"""C-20 step 2: the one thumbprint helper behind certificate-bound tokens (RFC 8705).

``cnf.x5t#S256`` is the base64url (no padding) SHA-256 of the DER certificate; the
existing ``cert_thumbprint`` claim is the same digest in hex. Both must come from one
function, so a test vector pins them to the same bytes.
"""
import base64
import hashlib

import pytest

from core.zerotrust import cert_binding as cb

# SHA-256("abc"), the FIPS 180-4 vector, standing in for a DER blob (the helper hashes
# bytes; it never parses them).
DER = b"abc"
HEX = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
B64URL = "ungWv48Bz-pBQUDeXa4iI7ADYaOWF3qctBD_YfIAFa0"


def test_one_vector_gives_both_encodings_of_the_same_digest():
    assert cb.thumbprint_hex(DER) == HEX
    assert cb.x5t_s256(DER) == B64URL
    # same digest, two encodings: decode the b64url and compare with the hex
    pad = "=" * (-len(B64URL) % 4)
    assert base64.urlsafe_b64decode(B64URL + pad).hex() == HEX


def test_x5t_has_no_padding_and_uses_the_url_alphabet():
    for blob in (b"", b"a", b"ab", b"abc", bytes(range(256)) * 3):
        t = cb.x5t_s256(blob)
        assert "=" not in t and "+" not in t and "/" not in t
        assert len(t) == 43      # 32 bytes -> 43 base64url characters
        assert t == base64.urlsafe_b64encode(hashlib.sha256(blob).digest()).rstrip(b"=").decode()


def test_cnf_claim_shape():
    assert cb.cnf_claim(DER) == {"x5t#S256": B64URL}


# --- matches(): the accepts-good case and each refusal -------------------------------
def test_matches_accepts_the_bound_certificate():
    assert cb.matches({"cnf": {"x5t#S256": B64URL}}, DER) is True


@pytest.mark.parametrize("claims, der", [
    ({"cnf": {"x5t#S256": B64URL}}, b"another certificate"),   # a different cert
    ({"cnf": {"x5t#S256": B64URL}}, None),                     # no handshake cert
    ({"cnf": {"x5t#S256": B64URL}}, b""),                      # empty is no cert
    ({}, DER),                                                 # token not bound
    ({"cnf": None}, DER),
    ({"cnf": "x"}, DER),                                       # malformed cnf
    ({"cnf": {}}, DER),
    ({"cnf": {"x5t#S256": ""}}, DER),
    ({"cnf": {"x5t#S256": 7}}, DER),
    ({"cnf": {"x5t#S256": HEX}}, DER),                         # hex is not the RFC encoding
    ({"cnf": {"x5t#S256": "ünicode"}}, DER),                   # non-ASCII must refuse, not raise
])
def test_matches_refuses(claims, der):
    assert cb.matches(claims, der) is False


# --- the sentinel and the flag --------------------------------------------------------
def test_unchecked_is_a_distinct_sentinel_not_none():
    assert cb.UNCHECKED is not None and cb.UNCHECKED != b"" and cb.UNCHECKED is cb.UNCHECKED


@pytest.mark.parametrize("value, expected", [
    (None, False), ("", False), ("0", False), ("no", False), ("1", True),
    ("true", True), ("TRUE", True), (" 1 ", True), ("True", True), ("yes", True),
    ("on", True), ("False", False), ("off", False),
])
def test_flag_is_read_at_call_time(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("ZT_CERT_BOUND_TOKENS", raising=False)
    else:
        monkeypatch.setenv("ZT_CERT_BOUND_TOKENS", value)
    assert cb.bound_tokens_enabled() is expected


@pytest.mark.parametrize("value", ["maybe", "2", "enable", "tru"])
def test_an_unrecognised_flag_value_is_refused_not_read_as_off(monkeypatch, value):
    monkeypatch.setenv("ZT_CERT_BOUND_TOKENS", value)
    with pytest.raises(ValueError):
        cb.bound_tokens_enabled()
    from gateway.startup import uvicorn_tls_kwargs
    with pytest.raises(ValueError):        # the gateway refuses to start on a typo
        uvicorn_tls_kwargs()
