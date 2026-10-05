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

Every failure RAISES ``NetworkEnforcementError``. There is no fallback and no
"best effort": a quarantine that could not be applied must be reported as not
applied, so the caller can fail closed (QUARANTINED_PENDING).

Idempotency is by rule comment (``zt-q:<device_id>``): ``isolate`` reads the
table first and applies nothing if the device's rules are already present.
"""
from __future__ import annotations

import ipaddress
import json
import re
import shutil
import subprocess
import threading

from loguru import logger

TABLE_FAMILY = "inet"
TABLE_NAME = "ztiot"
MGMT_PORT = 8443
_DEVICE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


class NetworkEnforcementError(RuntimeError):
    """nft failed, or the read-back did not show the rule that was applied."""


def _comment(device_id: str) -> str:
    return f"zt-q:{device_id}"


class NftEnforcer:
    """Apply / read back / remove per-device quarantine rules with ``nft``."""

    def __init__(self, nft_path: str | None = None, table: str = TABLE_NAME,
                 mgmt_port: int = MGMT_PORT, timeout_s: float = 5.0):
        self.nft = nft_path or shutil.which("nft") or "/usr/sbin/nft"
        self.table = table
        self.mgmt_port = int(mgmt_port)
        self.timeout_s = timeout_s
        self._lock = threading.Lock()

    # ------------------------------------------------------------- plumbing
    def _run(self, args: list[str], stdin: str | None = None) -> str:
        proc = subprocess.run([self.nft, *args], input=stdin, text=True,
                              capture_output=True, timeout=self.timeout_s)
        if proc.returncode != 0:
            raise NetworkEnforcementError(
                f"nft {' '.join(args)} failed (rc={proc.returncode}): "
                f"{proc.stderr.strip()[:300]}")
        return proc.stdout

    def ensure_table(self) -> None:
        """Create the base table + chains. Called ONCE at gateway start-up,
        never from ``isolate`` — re-creating a missing table there would hide
        exactly the breakage the fail-closed path exists to catch."""
        self._run(["-f", "-"], stdin=(
            f"table {TABLE_FAMILY} {self.table} {{\n"
            f"  chain forward {{ type filter hook forward priority -10; policy accept; }}\n"
            f"  chain input {{ type filter hook input priority -10; policy accept; }}\n"
            f"}}\n"))
        logger.info(f"nftables table {TABLE_FAMILY} {self.table} ready")

    # ------------------------------------------------------------- readback
    def ruleset_text(self) -> str:
        """``nft list ruleset`` verbatim (for the evidence file)."""
        return self._run(["list", "ruleset"])

    def device_rules(self, device_id: str) -> list[dict]:
        """The device's quarantine rules as nft reports them (JSON read-back)."""
        out = json.loads(self._run(["-j", "list", "table", TABLE_FAMILY, self.table]))
        tag = _comment(device_id)
        return [item["rule"] for item in out.get("nftables", [])
                if "rule" in item and item["rule"].get("comment") == tag]

    # ------------------------------------------------------------ enforcement
    def isolate(self, device_id: str, device_ip: str) -> dict:
        """Quarantine-segment rules for one device. Idempotent.

        Returns ``{"applied": bool, "rules": [...]}`` where ``rules`` is the
        READ-BACK, not what was sent. Raises if the read-back does not contain
        all four rules.
        """
        with self._lock:
            applied = self.apply(device_id, device_ip)
            rules = self.confirm(device_id, expected=4)
        return {"applied": applied, "rules": rules}

    def apply(self, device_id: str, device_ip: str) -> bool:
        """Send the device's four quarantine rules unless they are already
        present. Returns True iff rules were sent. ``confirm`` must follow."""
        if not _DEVICE_RE.match(device_id):
            raise NetworkEnforcementError(f"refusing unsafe device id {device_id!r}")
        ip = str(ipaddress.ip_address(device_ip))
        tag = _comment(device_id)
        present = len(self.device_rules(device_id))
        if present == 4:
            return False
        if present:
            raise NetworkEnforcementError(
                f"{device_id} has a partial quarantine ({present}/4 rules)")
        self._run(["-f", "-"], stdin=(
            f"add rule {TABLE_FAMILY} {self.table} forward ip saddr {ip} drop comment \"{tag}\"\n"
            f"add rule {TABLE_FAMILY} {self.table} forward ip daddr {ip} drop comment \"{tag}\"\n"
            f"add rule {TABLE_FAMILY} {self.table} input ip saddr {ip} tcp dport {self.mgmt_port} accept comment \"{tag}\"\n"
            f"add rule {TABLE_FAMILY} {self.table} input ip saddr {ip} drop comment \"{tag}\"\n"))
        logger.warning(f"nftables quarantine applied: {device_id} ({ip})")
        return True

    def confirm(self, device_id: str, expected: int = 4) -> list[dict]:
        rules = self.device_rules(device_id)
        if len(rules) != expected:
            raise NetworkEnforcementError(
                f"read-back for {device_id}: {len(rules)} quarantine rule(s), "
                f"expected {expected}")
        return rules

    def release(self, device_id: str) -> int:
        """Remove the device's quarantine rules (operator restore). Returns the
        number removed; raises if any remain afterwards."""
        with self._lock:
            removed = 0
            for rule in self.device_rules(device_id):
                self._run(["delete", "rule", TABLE_FAMILY, self.table,
                           rule["chain"], "handle", str(rule["handle"])])
                removed += 1
            left = self.device_rules(device_id)
        if left:
            raise NetworkEnforcementError(
                f"release {device_id}: {len(left)} rule(s) still present")
        logger.info(f"nftables quarantine released: {device_id} ({removed} rules)")
        return removed
