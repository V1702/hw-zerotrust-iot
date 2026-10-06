"""Network isolation that EXECUTES: nftables rules applied in the gateway's
network namespace and read back (R1).

``MicroSegmentation`` models segments and has always produced iptables rule
*strings* that nothing applied. This class is the enforcement point those
strings never had: the gateway is the router for every device namespace, so a
rule in its ``forward`` hook cuts the device off from the broker, and a rule in
its ``input`` hook decides what of the gateway itself the device may still
reach. Section K's QUARANTINED effect, "device moved to a quarantine segment",
is implemented as the quarantine segment's rule set from ``micro_seg``:
management traffic (tcp/8443 to the gateway) allowed, everything else dropped.

R1 fix round (latency): the four quarantine rules are created ONCE, at start-up,
against a pre-created set ``@zt_quarantine``. Quarantining a device is then ONE
atomic element add, and the read-back is one in-process ``list table`` that
must show both the device's address in the set AND all four rules that match
the set. Both go through libnftables in-process (resident netlink, no fork of
``nft`` per stage): the subprocess path cost ~48 ms per quarantine, ~0.5 ms here.
A device is isolated iff its address is in the set and the four set rules are
present; ``device_rules`` returns exactly the rules that currently apply to it.

Every failure RAISES ``NetworkEnforcementError``. There is no fallback and no
"best effort": a quarantine that could not be applied must be reported as not
applied, so the caller can fail closed (QUARANTINED_PENDING).
"""
from __future__ import annotations

import ctypes
import ipaddress
import json
import re
import threading

from loguru import logger

TABLE_FAMILY = "inet"
TABLE_NAME = "ztiot"
SET_NAME = "zt_quarantine"
MGMT_PORT = 8443
RULE_TAG = "zt-q:set"
_DEVICE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_NFT_CTX_OUTPUT_JSON = 1 << 4


class NetworkEnforcementError(RuntimeError):
    """nft failed, or the read-back did not show the rule that was applied."""


class _LibNft:
    """Minimal ctypes binding to libnftables (the library ``nft`` itself uses).

    One context, reused: its netlink socket is resident. Not thread-safe on its
    own; NftEnforcer serialises every call under its lock.
    """

    def __init__(self, soname: str = "libnftables.so.1"):
        try:
            lib = ctypes.CDLL(soname)
        except OSError as exc:
            raise NetworkEnforcementError(f"libnftables unavailable: {exc}") from exc
        lib.nft_ctx_new.restype = ctypes.c_void_p
        lib.nft_ctx_new.argtypes = [ctypes.c_uint32]
        lib.nft_ctx_free.argtypes = [ctypes.c_void_p]
        lib.nft_ctx_buffer_output.argtypes = [ctypes.c_void_p]
        lib.nft_ctx_buffer_error.argtypes = [ctypes.c_void_p]
        lib.nft_ctx_output_set_flags.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        lib.nft_ctx_get_output_buffer.restype = ctypes.c_char_p
        lib.nft_ctx_get_output_buffer.argtypes = [ctypes.c_void_p]
        lib.nft_ctx_get_error_buffer.restype = ctypes.c_char_p
        lib.nft_ctx_get_error_buffer.argtypes = [ctypes.c_void_p]
        lib.nft_run_cmd_from_buffer.restype = ctypes.c_int
        lib.nft_run_cmd_from_buffer.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        self._lib = lib
        self._ctx = None
        self.reopen()

    def reopen(self) -> None:
        """Drop the context (and its netlink socket) and make a new one."""
        if self._ctx:
            self._lib.nft_ctx_free(self._ctx)
            self._ctx = None
        ctx = self._lib.nft_ctx_new(0)
        if not ctx:
            raise NetworkEnforcementError("nft_ctx_new failed")
        self._lib.nft_ctx_buffer_output(ctx)
        self._lib.nft_ctx_buffer_error(ctx)
        self._ctx = ctx

    def run(self, cmd: str, json_out: bool = False) -> str:
        if not self._ctx:
            raise NetworkEnforcementError("no libnftables context (reopen failed)")
        self._lib.nft_ctx_output_set_flags(self._ctx, _NFT_CTX_OUTPUT_JSON if json_out else 0)
        rc = self._lib.nft_run_cmd_from_buffer(self._ctx, cmd.encode())
        out = (self._lib.nft_ctx_get_output_buffer(self._ctx) or b"").decode()
        err = (self._lib.nft_ctx_get_error_buffer(self._ctx) or b"").decode()
        if rc != 0:
            raise NetworkEnforcementError(
                f"nft {cmd.splitlines()[0][:120]!r} failed (rc={rc}): {err.strip()[:300]}")
        return out


class NftEnforcer:
    """Apply / read back / remove per-device quarantine with libnftables."""

    def __init__(self, table: str = TABLE_NAME, mgmt_port: int = MGMT_PORT,
                 backend: _LibNft | None = None):
        self.table = table
        self.mgmt_port = int(mgmt_port)
        self._backend = backend
        self._lock = threading.Lock()
        self._ips: dict[str, str] = {}

    # ------------------------------------------------------------- plumbing
    @property
    def _nft(self) -> _LibNft:
        # Loaded on first USE, not at construction: like the old subprocess
        # path, a host without libnftables fails only when enforcement is
        # attempted (and that failure raises -> fail closed).
        if self._backend is None:
            self._backend = _LibNft()
        return self._backend

    def reopen(self) -> None:
        """New libnftables context (fault-injection and recovery hook)."""
        with self._lock:
            self._nft.reopen()

    def _rules_text(self) -> str:
        t, s, tag = f"{TABLE_FAMILY} {self.table}", SET_NAME, RULE_TAG
        return (f"add rule {t} forward ip saddr @{s} drop comment \"{tag}\"\n"
                f"add rule {t} forward ip daddr @{s} drop comment \"{tag}\"\n"
                f"add rule {t} input ip saddr @{s} tcp dport {self.mgmt_port} accept comment \"{tag}\"\n"
                f"add rule {t} input ip saddr @{s} drop comment \"{tag}\"\n")

    def ensure_table(self) -> None:
        """Create the base table, chains, the quarantine set and its four rules
        in ONE transaction. Called ONCE at gateway start-up, never from
        ``isolate`` — re-creating a missing table there would hide exactly the
        breakage the fail-closed path exists to catch."""
        with self._lock:
            self._nft.run(
                f"table {TABLE_FAMILY} {self.table} {{\n"
                f"  set {SET_NAME} {{ type ipv4_addr; }}\n"
                f"  chain forward {{ type filter hook forward priority -10; policy accept; }}\n"
                f"  chain input {{ type filter hook input priority -10; policy accept; }}\n"
                f"}}\n"
                f"flush chain {TABLE_FAMILY} {self.table} forward\n"
                f"flush chain {TABLE_FAMILY} {self.table} input\n"
                + self._rules_text())
        logger.info(f"nftables table {TABLE_FAMILY} {self.table} ready "
                    f"(set @{SET_NAME} + 4 quarantine rules)")

    # ------------------------------------------------------------- readback
    def ruleset_text(self) -> str:
        """``nft list ruleset`` verbatim (for the evidence file)."""
        with self._lock:
            return self._nft.run("list ruleset")

    def _readback(self) -> tuple[set[str], list[dict]]:
        """(addresses in the set, the set's quarantine rules) from the kernel."""
        out = json.loads(self._nft.run(f"list table {TABLE_FAMILY} {self.table}",
                                       json_out=True))
        elems: set[str] = set()
        rules: list[dict] = []
        for item in out.get("nftables", []):
            if "set" in item and item["set"].get("name") == SET_NAME:
                for e in item["set"].get("elem", []):
                    elems.add(e if isinstance(e, str) else json.dumps(e))
            elif "rule" in item and item["rule"].get("comment") == RULE_TAG:
                rules.append(item["rule"])
        return elems, rules

    def device_rules(self, device_id: str) -> list[dict]:
        """The quarantine rules that currently apply to the device, as nft
        reports them: the four set rules iff its address is in the set, else []."""
        ip = self._ips.get(device_id)
        if ip is None:
            return []
        with self._lock:
            elems, rules = self._readback()
        return rules if ip in elems else []

    # ------------------------------------------------------------ enforcement
    def isolate(self, device_id: str, device_ip: str) -> dict:
        """Quarantine one device. Idempotent. ``rules`` is the READ-BACK."""
        applied = self.apply(device_id, device_ip)
        rules = self.confirm(device_id)
        return {"applied": applied, "rules": rules}

    def apply(self, device_id: str, device_ip: str) -> bool:
        """Add the device's address to @zt_quarantine (one atomic element add).
        Returns True iff it was not already there. ``confirm`` must follow."""
        if not _DEVICE_RE.match(device_id):
            raise NetworkEnforcementError(f"refusing unsafe device id {device_id!r}")
        ip = str(ipaddress.IPv4Address(device_ip))
        with self._lock:
            self._ips[device_id] = ip
            # `create element` fails if present: that IS the idempotency check,
            # done by the kernel in the same netlink transaction.
            try:
                self._nft.run(f"create element {TABLE_FAMILY} {self.table} {SET_NAME} {{ {ip} }}")
            except NetworkEnforcementError as exc:
                if "File exists" not in str(exc):
                    raise
                return False
        logger.warning(f"nftables quarantine applied: {device_id} ({ip})")
        return True

    def confirm(self, device_id: str, expected: int = 4) -> list[dict]:
        ip = self._ips.get(device_id)
        with self._lock:
            elems, rules = self._readback()
        if ip is None or ip not in elems:
            raise NetworkEnforcementError(
                f"read-back for {device_id}: {ip} is NOT in @{SET_NAME}")
        if len(rules) != expected:
            raise NetworkEnforcementError(
                f"read-back for {device_id}: {len(rules)} quarantine rule(s) match "
                f"@{SET_NAME}, expected {expected}")
        return rules

    def release(self, device_id: str) -> int:
        """Remove the device from the quarantine set (operator restore).
        Returns 1 if it was isolated, 0 if not; raises if it is still there."""
        ip = self._ips.get(device_id)
        if ip is None:
            return 0
        with self._lock:
            elems, _ = self._readback()
            removed = 0
            if ip in elems:
                self._nft.run(f"delete element {TABLE_FAMILY} {self.table} {SET_NAME} {{ {ip} }}")
                removed = 1
            elems, _ = self._readback()
        if ip in elems:
            raise NetworkEnforcementError(f"release {device_id}: {ip} still in @{SET_NAME}")
        logger.info(f"nftables quarantine released: {device_id} ({ip})")
        return removed
