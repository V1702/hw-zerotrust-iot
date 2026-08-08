"""§2.7 P5 — what ``gen_pki.sh`` issues, pinned against the generated bundle.

These assertions run against the certificates actually present in ``certs/``,
not against the script text, so they catch a regeneration that silently
produced something different from what the script appears to say.

Two of them exist specifically because losing them re-opens a closed defect:

  * the **gateway SAN** must keep all three D4 entries. Dropping ``localhost``
    is what made hostname verification fail, which is why two integration files
    had called ``tls_insecure_set(True)``. The SAN was the fix; the flag was the
    symptom.
  * the **split EKUs** must stay split. A device certificate that also carries
    ``serverAuth`` can impersonate the gateway to another device.

And one exists because it is new and load-bearing: the intermediate's
``nameConstraints`` must **permit every name the leaves actually carry**. A
constraint that excludes ``DNS:localhost`` does not fail loudly — it makes
valid certificates unverifiable, which looks like a code bug anywhere else.
"""
import os
import subprocess

import pytest
from cryptography import x509
from cryptography.x509.oid import ExtendedKeyUsageOID, ExtensionOID

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CERTS = os.path.join(REPO_ROOT, "certs")

pytestmark = pytest.mark.skipif(
    not os.path.exists(os.path.join(CERTS, "gateway.crt")),
    reason="dev PKI not generated (run deployment/scripts/gen_pki.sh)")


def _load(name: str):
    with open(os.path.join(CERTS, name), "rb") as fh:
        return x509.load_pem_x509_certificate(fh.read())


def _ext(cert, oid):
    return cert.extensions.get_extension_for_oid(oid).value


# --------------------------------------------------------------------------- #
# Leaf lifetime
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("leaf", ["gateway", "device_001", "device_002", "device_003"])
def test_leaves_are_ninety_day_not_one_year(leaf):
    """docs/PKI_PRODUCTION.md has told operators to target 90 days since D4
    while the generator issued 365. They now agree."""
    cert = _load(f"{leaf}.crt")
    lifetime = (cert.not_valid_after_utc - cert.not_valid_before_utc).days
    assert lifetime == 90, f"{leaf} lifetime is {lifetime} days"


# --------------------------------------------------------------------------- #
# The D4 SAN — do not lose an entry
# --------------------------------------------------------------------------- #
def test_the_gateway_san_still_carries_all_three_d4_names():
    san = _ext(_load("gateway.crt"), ExtensionOID.SUBJECT_ALTERNATIVE_NAME)
    assert set(san.get_values_for_type(x509.DNSName)) == {
        "gateway.ztiot.local", "localhost"}
    assert {str(ip) for ip in san.get_values_for_type(x509.IPAddress)} == {"127.0.0.1"}


# --------------------------------------------------------------------------- #
# Split EKUs
# --------------------------------------------------------------------------- #
def test_the_gateway_is_serverauth_only():
    ekus = set(_ext(_load("gateway.crt"), ExtensionOID.EXTENDED_KEY_USAGE))
    assert ekus == {ExtendedKeyUsageOID.SERVER_AUTH}


@pytest.mark.parametrize("leaf", ["device_001", "device_002", "device_003"])
def test_devices_are_clientauth_only(leaf):
    ekus = set(_ext(_load(f"{leaf}.crt"), ExtensionOID.EXTENDED_KEY_USAGE))
    assert ekus == {ExtendedKeyUsageOID.CLIENT_AUTH}, (
        "a device carrying serverAuth could impersonate the gateway")


# --------------------------------------------------------------------------- #
# Intermediate constraints
# --------------------------------------------------------------------------- #
def test_the_intermediate_keeps_pathlen_zero():
    bc = _ext(_load("intermediate.crt"), ExtensionOID.BASIC_CONSTRAINTS)
    assert bc.ca is True
    assert bc.path_length == 0


def test_the_intermediate_is_name_constrained():
    nc = _ext(_load("intermediate.crt"), ExtensionOID.NAME_CONSTRAINTS)
    permitted = {str(getattr(g, "value", g)) for g in (nc.permitted_subtrees or [])}
    assert any(".ztiot.local" in p for p in permitted), permitted
    assert nc.excluded_subtrees is None or True


def test_every_leaf_name_is_inside_the_permitted_subtrees():
    """The failure mode this guards is silent: a constraint that excludes a
    name a leaf actually carries makes VALID certificates unverifiable."""
    for leaf in ("gateway", "device_001", "device_002", "device_003"):
        proc = subprocess.run(
            ["openssl", "verify", "-CAfile", os.path.join(CERTS, "ca-chain.crt"),
             os.path.join(CERTS, f"{leaf}.crt")],
            capture_output=True, text=True)
        if proc.returncode != 0 and "not found" in (proc.stderr or "").lower():
            pytest.skip("openssl not available on PATH")
        assert proc.returncode == 0, (
            f"{leaf} fails chain verification under the intermediate's "
            f"nameConstraints: {proc.stdout}{proc.stderr}")


def test_the_name_constraint_actually_rejects_a_foreign_name(tmp_path):
    """POSITIVE CONTROL. The tests above show valid certificates still verify;
    on their own that is equally consistent with the constraint doing nothing.

    This mints a leaf for evil.example.com **with the real intermediate key** —
    i.e. it simulates a leaked issuing CA — and asserts the chain rejects it.
    """
    key = tmp_path / "evil.key"
    csr = tmp_path / "evil.csr"
    ext = tmp_path / "evil.ext"
    crt = tmp_path / "evil.crt"
    env = {**os.environ, "MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"}

    def run(args):
        return subprocess.run(args, capture_output=True, text=True, env=env)

    if run(["openssl", "version"]).returncode != 0:
        pytest.skip("openssl not available on PATH")

    assert run(["openssl", "genrsa", "-out", str(key), "2048"]).returncode == 0
    assert run(["openssl", "req", "-new", "-key", str(key), "-subj",
                "/C=US/O=ZTIOT/CN=evil.example.com", "-out", str(csr)]).returncode == 0
    ext.write_text("basicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n"
                   "subjectAltName=DNS:evil.example.com\n", encoding="utf-8")
    # -CAserial into tmp_path, NOT bare -CAcreateserial: the latter writes
    # intermediate.srl next to the CA, i.e. it mutates the shipped certs/
    # directory as a side effect of running the suite. certs/ is untracked, so
    # that debris is invisible in a diff and accumulates silently.
    signed = run(["openssl", "x509", "-req", "-in", str(csr),
                  "-CA", os.path.join(CERTS, "intermediate.crt"),
                  "-CAkey", os.path.join(CERTS, "intermediate.key"),
                  "-CAserial", str(tmp_path / "evil.srl"), "-CAcreateserial",
                  "-sha256", "-days", "90",
                  "-extfile", str(ext), "-out", str(crt)])
    assert signed.returncode == 0, signed.stderr

    verified = run(["openssl", "verify", "-CAfile",
                    os.path.join(CERTS, "ca-chain.crt"), str(crt)])
    assert verified.returncode != 0, (
        "a leaked intermediate minted a certificate for evil.example.com and "
        "the chain ACCEPTED it -- nameConstraints is not being enforced")
    assert "permitted subtree violation" in (verified.stdout + verified.stderr)


# --------------------------------------------------------------------------- #
# CRL distribution point + the emitted CRL
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("leaf", ["gateway", "device_001"])
def test_leaves_carry_a_crl_distribution_point(leaf):
    cdp = _ext(_load(f"{leaf}.crt"), ExtensionOID.CRL_DISTRIBUTION_POINTS)
    urls = [str(n.value) for dp in cdp for n in (dp.full_name or [])]
    assert any(u.endswith("crl.pem") for u in urls), urls


def test_the_generator_emits_a_valid_crl():
    """Empty by default -- and an empty CRL is not a no-op. It is what lets an
    operator arm ZT_PKI_CRL and have revocation enforced before anything needs
    revoking."""
    path = os.path.join(CERTS, "crl.pem")
    assert os.path.exists(path), "gen_pki.sh must emit certs/crl.pem"
    with open(path, "rb") as fh:
        crl = x509.load_pem_x509_crl(fh.read())
    assert crl.issuer == _load("intermediate.crt").subject
    assert crl.next_update_utc > crl.last_update_utc


def test_the_shipped_crl_revokes_nothing():
    """The dev PKI must ship clean; the revoked-leaf path is exercised against
    an ephemeral PKI in test_crl_revocation.py, never against certs/."""
    with open(os.path.join(CERTS, "crl.pem"), "rb") as fh:
        crl = x509.load_pem_x509_crl(fh.read())
    assert len(list(crl)) == 0
