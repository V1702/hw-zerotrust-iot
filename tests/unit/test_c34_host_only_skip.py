"""C-34 (#84): host_only tests skip, with a reason, outside the deployed checkout."""
from tests.conftest import host_only_skip_reason


def test_skipped_with_reason_when_the_checkout_has_no_intermediate_cert(tmp_path):
    assert "certs/intermediate.crt absent" in host_only_skip_reason({}, tmp_path)


def test_runs_when_the_intermediate_cert_exists(tmp_path):
    (tmp_path / "certs").mkdir()
    (tmp_path / "certs" / "intermediate.crt").write_text("x")
    assert host_only_skip_reason({}, tmp_path) is None


def test_docker_stack_runs_without_the_cert_and_ci_always_skips(tmp_path):
    assert host_only_skip_reason({"ZT_DOCKER_STACK": "1"}, tmp_path) is None
    (tmp_path / "certs").mkdir()
    (tmp_path / "certs" / "intermediate.crt").write_text("x")
    assert host_only_skip_reason({"ZT_CI": "1"}, tmp_path) == "skipped in CI"
