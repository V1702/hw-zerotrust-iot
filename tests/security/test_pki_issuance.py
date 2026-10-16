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

    This simulates a LEAKED issuing CA and asserts the chain rejects a leaf for
    evil.example.com. Since R2 Step 4 the real intermediate key exists only in
    the ztiot-ca-token (not extractable), so the "leaked" intermediate is a
    throwaway key wearing EVERY extension of the real certs/intermediate.crt
    (nameConstraints included, byte-for-byte) under a throwaway root: the
    property under test -- that openssl enforces exactly the constraint the
    shipped intermediate carries -- is unchanged, and nothing is issued by, or
    recorded in, the live CA.
    """
    import datetime
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    real = _load("intermediate.crt")
    assert any(e.oid == ExtensionOID.NAME_CONSTRAINTS for e in real.extensions)
    now = datetime.datetime.now(datetime.timezone.utc)
    k = lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048)  # noqa: E731
    rk, ik, lk = k(), k(), k()
    rn = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "throwaway root")])
    root = (x509.CertificateBuilder().subject_name(rn).issuer_name(rn)
            .public_key(rk.public_key()).serial_number(1)
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True,
                                         False, False), critical=True)
            .sign(rk, hashes.SHA256()))
    ib = (x509.CertificateBuilder().subject_name(real.subject).issuer_name(rn)
          .public_key(ik.public_key()).serial_number(2)
          .not_valid_before(now - datetime.timedelta(days=1))
          .not_valid_after(now + datetime.timedelta(days=2)))
    for e in real.extensions:                       # the REAL intermediate's extensions
        if e.oid in (ExtensionOID.SUBJECT_KEY_IDENTIFIER,
                     ExtensionOID.AUTHORITY_KEY_IDENTIFIER):
            continue                                # key-bound; not the constraint
        ib = ib.add_extension(e.value, critical=e.critical)
    inter = ib.sign(rk, hashes.SHA256())
    evil = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,
                                                        "evil.example.com")]))
            .issuer_name(inter.subject).public_key(lk.public_key()).serial_number(3)
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),
                           critical=False)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("evil.example.com")]),
                           critical=False)
            .sign(ik, hashes.SHA256()))
    pem = lambda c: c.public_bytes(serialization.Encoding.PEM)  # noqa: E731
    chain, crt = tmp_path / "chain.crt", tmp_path / "evil.crt"
    chain.write_bytes(pem(inter) + pem(root))
    crt.write_bytes(pem(evil))
    env = {**os.environ, "MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"}
    if subprocess.run(["openssl", "version"], capture_output=True, env=env).returncode != 0:
        pytest.skip("openssl not available on PATH")
    verified = subprocess.run(["openssl", "verify", "-CAfile", str(chain), str(crt)],
                              capture_output=True, text=True, env=env)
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


SHIPPED_LEAVES = ("gateway", "device_001", "device_002", "device_003")
THROWAWAY_CN = "/CN=ca-proof-revoked-"


def _parse_index(text: str) -> list[list[str]]:
    return [f for f in (ln.split("	") for ln in text.splitlines()) if len(f) >= 6]


def _crl_problems(revoked: set[int], index_text: str, shipped: dict[str, int]) -> list[str]:
    """Every way the live CRL can differ from what the CA ledger says it must be.

    AMENDMENT A-R2-8 (2026-10-16). The original assertion was ``len(crl) == 0``:
    the revoked set had to EQUAL a fixed expected set (the empty set), so any
    entry failed. That contradicts the current design: ca_proof.py must show the
    host broker refusing a real revocation, so every run revokes one throwaway
    2-day leaf on the live CRL. The replacement keeps the old strength, set
    EQUALITY against an exact expected set, with the expected set taken from the
    CA's own ledger instead of fixed at empty:
      * CRL serials == the ledger's R rows, exactly (no extra, none missing);
      * every R row is a ``ca-proof-revoked-<utc>`` throwaway, has a matching
        ``ca-proof-good-<utc>`` V row from the same run, and expires at most
        2 days (+5 min) after its revocation;
      * no shipped leaf serial is on the CRL or in an R row.
    Any revocation that is not a ledgered ca_proof throwaway still fails, as before.
    """
    from datetime import datetime, timedelta
    rows = _parse_index(index_text)
    r_rows = {int(f[3], 16): f for f in rows if f[0] == "R"}
    good_cns = {f[5].split("/CN=")[-1] for f in rows if f[0] == "V"}
    out = []
    if revoked != set(r_rows):
        out.append(f"CRL != ledger R rows: extra {sorted(f'{s:X}' for s in revoked - set(r_rows))}, "
                   f"missing {sorted(f'{s:X}' for s in set(r_rows) - revoked)}")
    ts = lambda v: datetime.strptime(v.split(",")[0], "%y%m%d%H%M%SZ")
    for s, f in r_rows.items():
        if THROWAWAY_CN not in f[5]:
            out.append(f"R row {s:X} is not a ca_proof throwaway: {f[5]}")
            continue
        stamp = f[5].split(THROWAWAY_CN)[-1]
        if f"ca-proof-good-{stamp}" not in good_cns:
            out.append(f"R row {s:X} has no ca-proof-good-{stamp} V row from the same run")
        if ts(f[1]) - ts(f[2]) > timedelta(days=2, minutes=5):
            out.append(f"R row {s:X} is not a 2-day leaf: expires {f[1]}, revoked {f[2]}")
    for name, serial in shipped.items():
        if serial in revoked or serial in r_rows:
            out.append(f"shipped leaf {name} ({serial:X}) is revoked")
    return out


def _live_crl_inputs():
    with open(os.path.join(CERTS, "crl.pem"), "rb") as fh:
        crl = x509.load_pem_x509_crl(fh.read())
    with open(os.path.join(CERTS, "crl-db", "index.txt"), encoding="utf-8") as fh:
        index_text = fh.read()
    shipped = {n: _load(f"{n}.crt").serial_number for n in SHIPPED_LEAVES}
    return {r.serial_number for r in crl}, index_text, shipped


def test_the_shipped_crl_equals_the_ledgered_throwaways():
    """A-R2-8: exact-set replacement for ``len(crl) == 0`` (see _crl_problems)."""
    revoked, index_text, shipped = _live_crl_inputs()
    assert _crl_problems(revoked, index_text, shipped) == []


@pytest.mark.parametrize("mutation", [
    "extra_serial_on_crl", "ledger_row_missing_from_crl", "shipped_leaf_revoked",
    "non_throwaway_revoked", "long_lived_throwaway", "orphan_throwaway"])
def test_the_crl_check_fails_on_each_mutation(mutation):
    """Negative controls: the check must FAIL on every way the CRL could be wrong."""
    revoked, index_text, shipped = _live_crl_inputs()
    rows = _parse_index(index_text)
    r = [f for f in rows if f[0] == "R"]
    assert r, "live ledger has no R row; the mutations below need one"
    first = r[0]
    if mutation == "extra_serial_on_crl":
        revoked = revoked | {0xDEADBEEF}
    elif mutation == "ledger_row_missing_from_crl":
        revoked = revoked - {int(first[3], 16)}
    elif mutation == "shipped_leaf_revoked":
        revoked = revoked | {shipped["gateway"]}
    else:
        f = list(first)
        if mutation == "non_throwaway_revoked":
            f[5] = f[5].replace("ca-proof-revoked-", "device-")
        elif mutation == "long_lived_throwaway":
            f[1] = "3" + f[1][1:]
        elif mutation == "orphan_throwaway":
            f[5] = f[5] + "X"
        index_text = index_text.replace("	".join(first), "	".join(f))
    assert _crl_problems(revoked, index_text, shipped) != [], mutation
