"""Workstream D4 — TLS verification stays ON, and nothing silently disables it.

The defect this file exists for: ``tests/integration/benchmark.py`` called
``tls_insecure_set(True)`` on the line immediately after ``tls_set()``,
undoing the hostname verification the preceding four lines configured. The
"mTLS benchmark" was therefore measuring an unverified connection.

The gate test is ``test_no_unlabelled_verification_disabling_call_remains``:
it walks the repo so a future re-introduction fails here rather than in
production.
"""
import os
import re
import ssl
import subprocess
import sys

import pytest

from core.zerotrust.mtls_config import (
    DEV_ROOT_MARKERS, DevelopmentPKIInProductionError, MTLSConfig,
    PKI_STRICT_ENV, assert_pki_is_production_grade,
    ca_bundle_is_development_root, pki_strict_enabled)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CERTS = os.path.join(REPO_ROOT, "certs")
CA_CHAIN = os.path.join(CERTS, "ca-chain.crt")
GATEWAY_CRT = os.path.join(CERTS, "gateway.crt")

#: Calls that switch off certificate or hostname verification.
DANGEROUS = re.compile(
    r"tls_insecure_set\s*\(\s*True\s*\)"
    r"|verify\s*=\s*False"
    r"|CERT_NONE"
    r"|check_hostname\s*=\s*False")

#: A line is exempt only if the surrounding code explicitly justifies it.
LABEL = re.compile(r"NOT a weakening|dev-only|D4 audit", re.IGNORECASE)


@pytest.fixture(autouse=True)
def _strict_off(monkeypatch):
    monkeypatch.delenv(PKI_STRICT_ENV, raising=False)


def _tracked_source_files():
    out = subprocess.run(["git", "ls-files", "*.py", "*.sh", "*.ps1"],
                         cwd=REPO_ROOT, capture_output=True, text=True, check=True)
    return [p for p in out.stdout.splitlines() if p.strip()]


# --------------------------------------------------------------------------- #
# The gate: no unlabelled verification-disabling call anywhere
# --------------------------------------------------------------------------- #
#: This file necessarily contains the banned patterns -- as the regex that
#: detects them and as prose describing the defect. It is the only exclusion,
#: named by exact path rather than by a glob so nothing else can slip in
#: behind it.
SELF = "tests/security/test_tls_verification.py"


def _docstring_line_numbers(text: str) -> set[int]:
    """1-indexed lines occupied by a module/class/function DOCSTRING.

    Why this exists. The guard is a line regex, so it fires on *prose* that
    merely describes the banned call. It did: `tests/security/test_pki_issuance.py`
    documents, in its module docstring, why two integration files had once called
    ``tls_insecure_set(True)`` — a **closed** defect — and the suite went red on
    a file that contains no call at all.

    Two fixes were considered and both are recorded as WRONG: relaxing
    ``DANGEROUS`` edits a security gate to suit one file, and adding ``dev-only``
    to the prose defeats the guard by keyword on documentation. The correct fix
    is the one named at the time — teach the guard to tell code from prose.

    **Docstrings only, deliberately, not every string literal.** A string that
    is not a docstring can still be executed (``eval``, a shell command, a
    template), so exempting all of them would widen the hole the guard exists to
    close. A docstring is the one string position that can never be a call.
    """
    import ast

    lines: set[int] = set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return lines                          # unparseable: scan every line
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", None)
        if not body:
            continue
        first = body[0]
        if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)):
            end = getattr(first, "end_lineno", first.lineno) or first.lineno
            lines.update(range(first.lineno, end + 1))
    return lines


def scan_for_unlabelled_calls(rel: str, text: str) -> list[str]:
    """The gate's body, exposed so it can be positive-controlled.

    A guard that has only ever been run over a clean tree is not known to
    detect anything. See ``test_the_guard_still_catches_a_real_call``.
    """
    lines = text.splitlines()
    skip = _docstring_line_numbers(text) if rel.endswith(".py") else set()
    offenders = []
    for i, line in enumerate(lines):
        if not DANGEROUS.search(line):
            continue
        if line.lstrip().startswith("#"):
            continue                          # a comment describing the ban
        if (i + 1) in skip:
            continue                          # prose in a docstring, not a call
        context = "\n".join(lines[max(0, i - 8):i + 2])
        if LABEL.search(context):
            continue                          # explicitly justified in place
        offenders.append(f"{rel}:{i + 1}: {line.strip()}")
    return offenders


def test_no_unlabelled_verification_disabling_call_remains():
    offenders = []
    for rel in _tracked_source_files():
        if rel.replace("\\", "/") == SELF:
            continue
        path = os.path.join(REPO_ROOT, rel)
        try:
            text = open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        offenders.extend(scan_for_unlabelled_calls(rel, text))
    assert not offenders, (
        "verification-disabling call with no explicit justification:\n"
        + "\n".join(offenders))


def test_the_guard_still_catches_a_real_call():
    """The positive control. Teaching the guard about docstrings must not
    teach it to miss code — including a real call that sits *directly below*
    an exempted docstring, which is the failure mode a line-range fix invites."""
    real = ('"""A module docstring that merely mentions verify=False."""\n'
            "import requests\n"
            "requests.get('https://x', verify=False)\n")
    found = scan_for_unlabelled_calls("fake.py", real)
    assert len(found) == 1, found
    assert ":3:" in found[0], found

    for src in ("client.tls_insecure_set(True)\n",
                "ctx.verify_mode = ssl.CERT_NONE\n",
                "ctx.check_hostname = False\n"):
        assert scan_for_unlabelled_calls("fake.py", src), src


def test_the_guard_ignores_prose_in_a_docstring():
    """The negative control, on the real file that exposed the defect."""
    text = open(os.path.join(REPO_ROOT, "tests", "security",
                             "test_pki_issuance.py"), encoding="utf-8").read()
    assert "tls_insecure_set(True)" in text, (
        "the prose that motivated this test is gone; re-check the guard")
    assert scan_for_unlabelled_calls("tests/security/test_pki_issuance.py",
                                     text) == []


def test_the_audit_file_itself_makes_no_insecure_call():
    """The audit above skips this file, because it must contain the banned
    patterns as a regex and as prose. That exclusion is text-based, so cover
    the gap structurally: parse the file and assert no REAL call survives.
    Comments and string literals cannot hide in an AST."""
    import ast

    tree = ast.parse(open(os.path.join(REPO_ROOT, SELF), encoding="utf-8").read())
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name == "tls_insecure_set":
                problems.append(f"tls_insecure_set call at line {node.lineno}")
            for kw in node.keywords:
                if (kw.arg == "verify" and isinstance(kw.value, ast.Constant)
                        and kw.value.value is False):
                    problems.append(f"verify=False at line {node.lineno}")
        if isinstance(node, ast.Attribute) and node.attr == "CERT_NONE":
            problems.append(f"CERT_NONE reference at line {node.lineno}")
    assert not problems, problems


def test_the_benchmark_no_longer_disables_verification():
    """The specific line named in the plan."""
    text = open(os.path.join(REPO_ROOT, "tests", "integration", "benchmark.py"),
                encoding="utf-8").read()
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        assert "tls_insecure_set" not in stripped, stripped


def test_the_benchmark_fallback_names_its_reason():
    """A silent fallback made a TLS failure look like a missing broker."""
    text = open(os.path.join(REPO_ROOT, "tests", "integration", "benchmark.py"),
                encoding="utf-8").read()
    assert "in_process_fallback[" in text, "fallback label must carry the error type"


# --------------------------------------------------------------------------- #
# The SAN fix — verification can actually succeed now
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(not os.path.exists(GATEWAY_CRT), reason="dev PKI not generated")
def test_gateway_certificate_covers_localhost():
    """Why verification had been disabled: the leaf did not cover localhost."""
    from cryptography import x509
    from cryptography.x509.oid import ExtensionOID

    cert = x509.load_pem_x509_certificate(open(GATEWAY_CRT, "rb").read())
    san = cert.extensions.get_extension_for_oid(
        ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
    names = set(san.get_values_for_type(x509.DNSName))
    addresses = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
    assert "localhost" in names, names
    assert "gateway.ztiot.local" in names, names
    assert "127.0.0.1" in addresses, addresses


@pytest.mark.skipif(not os.path.exists(GATEWAY_CRT), reason="dev PKI not generated")
def test_a_real_tls_handshake_to_localhost_verifies():
    """The proof that D4's SAN fix works: a genuine TLS handshake against a
    socket presenting gateway.crt, with hostname verification ON.

    This is the handshake that used to fail, and that both call sites papered
    over with tls_insecure_set(True) instead of fixing the certificate.
    """
    import socket
    import threading

    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(certfile=GATEWAY_CRT,
                               keyfile=os.path.join(CERTS, "gateway.key"))

    client_ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=CA_CHAIN)
    assert client_ctx.check_hostname is True
    assert client_ctx.verify_mode == ssl.CERT_REQUIRED

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    server_error = {}

    def serve():
        try:
            raw, _ = listener.accept()
            tls = server_ctx.wrap_socket(raw, server_side=True)
            try:
                tls.recv(16)
                tls.sendall(b"pong")       # orderly exchange, no teardown race
            finally:
                tls.close()
        except Exception as exc:                          # noqa: BLE001
            server_error["exc"] = exc

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
            # server_hostname="localhost" is the name that previously had no
            # SAN entry, so this line is the actual regression test.
            with client_ctx.wrap_socket(sock, server_hostname="localhost") as tls:
                assert tls.getpeercert() is not None
                tls.sendall(b"ping")
                assert tls.recv(16) == b"pong"
    finally:
        thread.join(timeout=10)
        listener.close()
    assert "exc" not in server_error, server_error.get("exc")


@pytest.mark.skipif(not os.path.exists(GATEWAY_CRT), reason="dev PKI not generated")
def test_the_gateway_leaf_chains_to_the_bundle():
    proc = subprocess.run(
        ["openssl", "verify", "-CAfile", CA_CHAIN, GATEWAY_CRT],
        capture_output=True, text=True)
    if proc.returncode != 0 and "not found" in (proc.stderr or "").lower():
        pytest.skip("openssl not available on PATH")
    assert proc.returncode == 0, proc.stdout + proc.stderr


# --------------------------------------------------------------------------- #
# ZT_PKI_STRICT
# --------------------------------------------------------------------------- #
def test_strict_is_off_by_default():
    assert pki_strict_enabled() is False


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on"])
def test_strict_accepts_the_usual_truthy_spellings(monkeypatch, value):
    monkeypatch.setenv(PKI_STRICT_ENV, value)
    assert pki_strict_enabled() is True


@pytest.mark.parametrize("value", ["0", "false", "no", "", "  "])
def test_strict_stays_off_for_falsey_values(monkeypatch, value):
    monkeypatch.setenv(PKI_STRICT_ENV, value)
    assert pki_strict_enabled() is False


@pytest.mark.skipif(not os.path.exists(CA_CHAIN), reason="dev PKI not generated")
def test_the_dev_bundle_is_detected_as_the_development_root():
    assert ca_bundle_is_development_root(CA_CHAIN) is True


@pytest.mark.skipif(not os.path.exists(CA_CHAIN), reason="dev PKI not generated")
def test_strict_mode_refuses_the_development_root(monkeypatch):
    monkeypatch.setenv(PKI_STRICT_ENV, "1")
    with pytest.raises(DevelopmentPKIInProductionError) as excinfo:
        assert_pki_is_production_grade(CA_CHAIN)
    assert "PKI_PRODUCTION.md" in str(excinfo.value)


@pytest.mark.skipif(not os.path.exists(CA_CHAIN), reason="dev PKI not generated")
def test_strict_mode_blocks_the_context_factory(monkeypatch):
    """The refusal must happen before a context trusting the dev root exists."""
    monkeypatch.setenv(PKI_STRICT_ENV, "1")
    with pytest.raises(DevelopmentPKIInProductionError):
        MTLSConfig().generate_ssl_context(
            CA_CHAIN, GATEWAY_CRT, os.path.join(CERTS, "gateway.key"))


@pytest.mark.skipif(not os.path.exists(CA_CHAIN), reason="dev PKI not generated")
def test_default_mode_still_builds_a_context_on_the_dev_pki():
    """Unset ZT_PKI_STRICT must be exactly today's behaviour."""
    ctx = MTLSConfig().generate_ssl_context(
        CA_CHAIN, GATEWAY_CRT, os.path.join(CERTS, "gateway.key"))
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3


def test_a_nonexistent_bundle_is_not_called_a_development_root(tmp_path):
    assert ca_bundle_is_development_root(str(tmp_path / "nope.crt")) is False


def test_strict_mode_allows_a_non_dev_bundle(monkeypatch, tmp_path):
    """A real CA bundle must pass strict mode."""
    monkeypatch.setenv(PKI_STRICT_ENV, "1")
    other = tmp_path / "real-ca.crt"
    other.write_text("-----BEGIN CERTIFICATE-----\nnot-the-ztiot-root\n"
                     "-----END CERTIFICATE-----\n", encoding="utf-8")
    assert_pki_is_production_grade(str(other))       # must not raise


# --------------------------------------------------------------------------- #
# Server-side check_hostname is labelled, not silently disabled
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(not os.path.exists(CA_CHAIN), reason="dev PKI not generated")
def test_server_context_still_requires_and_verifies_client_certs():
    """check_hostname=False on a server context is mandatory in Python and is
    not a weakening -- peer verification must still be on."""
    ctx = MTLSConfig().generate_ssl_context(
        CA_CHAIN, GATEWAY_CRT, os.path.join(CERTS, "gateway.key"),
        server_side=True)
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is False


@pytest.mark.skipif(not os.path.exists(CA_CHAIN), reason="dev PKI not generated")
def test_client_side_context_keeps_hostname_checking_on():
    ctx = MTLSConfig().generate_ssl_context(
        CA_CHAIN, os.path.join(CERTS, "device_001.crt"),
        os.path.join(CERTS, "device_001.key"), server_side=False)
    assert ctx.check_hostname is True
    assert ctx.verify_mode == ssl.CERT_REQUIRED


def test_the_production_pki_doc_exists_and_states_the_limitations():
    path = os.path.join(REPO_ROOT, "docs", "PKI_PRODUCTION.md")
    assert os.path.exists(path)
    text = open(path, encoding="utf-8").read()
    assert PKI_STRICT_ENV in text
    for phrase in ("self-signed", "CRL", "OCSP", "rotation"):
        assert phrase.lower() in text.lower(), phrase


# --------------------------------------------------------------------------- #
# §2.7 P0 — the record about where the CA key lives
#
# Four documents and one docstring said "certs/ca.key is in the repository, so
# anyone with a checkout can mint a trusted certificate". It was never true:
# certs/ is gitignored and has never been committed. The correction is not a
# downgrade -- an unprotected CA key on the gateway host, with no custody
# record and no commit history to audit, is at least as serious -- but a
# security document that is checkably wrong is worth less than one that is
# merely alarming, so the corrected form is pinned here.
# --------------------------------------------------------------------------- #
def test_the_certs_directory_is_untracked_apart_from_its_gitkeep():
    """The measurement the P0 correction rests on. If someone ever DOES commit
    a key, this fails and the docs become right again by accident -- which is
    exactly when you want to be told."""
    out = subprocess.run(["git", "ls-files", "certs/"], cwd=REPO_ROOT,
                         capture_output=True, text=True, check=True)
    tracked = [p for p in out.stdout.split() if p.strip()]
    assert tracked == ["certs/.gitkeep"], tracked

    log = subprocess.run(
        ["git", "log", "--all", "--oneline", "--", "certs/*.key", "certs/*.crt"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=True)
    assert log.stdout.strip() == "", log.stdout


@pytest.mark.parametrize("rel", [
    "docs/PKI_PRODUCTION.md",
    "docs/security_audit_report.md",
    "FUTURE_WORK.md",
    "WORKSTREAM_D_HANDOFF.md",
    "core/zerotrust/mtls_config.py",
])
def test_no_document_still_claims_the_ca_key_is_committed(rel):
    """The five sites P0 swept. A claim is 'live' only if it is not struck
    through -- these documents keep their history visible with ~~strikethrough~~
    by project convention, so a struck copy of the old sentence is the record,
    not a regression."""
    text = open(os.path.join(REPO_ROOT, rel), encoding="utf-8").read()
    live = re.sub(r"~~.*?~~", "", text, flags=re.S)
    banned = [
        # "certs/ca.key is in the repo" / "committed to the repository"
        re.compile(r"(?:key|ca\.key)[^.\n]{0,80}(?:is |are )?(?:in|committed to)"
                   r"[^.\n]{0,30}(?:the )?repo", re.IGNORECASE),
        # "anyone with the repo can mint ..." -- the same false claim stated as
        # a consequence rather than as a location. The true reach is anyone
        # with the HOST, or with a copy of certs/, not anyone with a checkout.
        re.compile(r"anyone with (?:a copy of )?(?:the |this )?(?:repo|checkout)"
                   r"[^.\n]{0,60}(?:mint|trusted certificate)", re.IGNORECASE),
    ]
    hits = [m.group(0) for pat in banned for m in pat.finditer(live)]
    assert not hits, f"{rel} still claims the CA key is in the repo: {hits}"


def test_the_strict_mode_refusal_names_the_real_limitation():
    """The exception message is what an operator actually reads. It must say
    where the key IS (this host, unprotected), not where it isn't."""
    from core.zerotrust import mtls_config

    doc = mtls_config.DevelopmentPKIInProductionError.__doc__ or ""
    assert "gitignored" in doc, "the docstring must state the key is not committed"
    assert "subject" in doc.lower(), "it must say detection is by subject NAME"
    for phrase in ("no HSM", "custody"):
        assert phrase.lower() in doc.lower(), phrase
