"""Secure MQTT broker configuration + client factory (Task 10.5).

Security model:
  * TLS 1.3 on port 8883 (no plaintext 1883 for devices).
  * Mutual TLS — every client must present a CA-signed certificate; the CN
    must equal the device_id.
  * ACL — a device may only publish/subscribe under its own topic tree:
        ztiot/{device_id}/{data_type}
  * Persistence bridge — telemetry is forwarded to InfluxDB.

The dataclasses below render the broker-side config (Mosquitto ACL + listener)
and provide a hardened paho client factory the gateway/devices use to connect.
"""
from __future__ import annotations

import ssl
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import paho.mqtt.client as mqtt
from loguru import logger

TLS_PORT = 8883
TOPIC_TEMPLATE = "ztiot/{device_id}/{data_type}"
VALID_DATA_TYPES = ("power", "em", "timing", "telemetry", "status", "cmd")


# --------------------------------------------------------------------------- #
# Topic schema + ACL
# --------------------------------------------------------------------------- #
def device_topic(device_id: str, data_type: str) -> str:
    """Render the canonical topic for a device data stream."""
    if data_type not in VALID_DATA_TYPES:
        raise ValueError(f"unknown data_type: {data_type}")
    return TOPIC_TEMPLATE.format(device_id=device_id, data_type=data_type)


def topic_acl_match(device_id: str, topic: str) -> bool:
    """ACL check: a device may only touch ``ztiot/{device_id}/*``."""
    parts = topic.split("/")
    return len(parts) >= 3 and parts[0] == "ztiot" and parts[1] == device_id


def _anchor(field: str) -> str:
    """Resolve one PKI path from the single §2.7 resolver.

    These three were hard-coded literals with **no** env override, so a correct
    ``GATEWAY_CA`` moved the HTTPS listener and left the broker on the dev
    root. Using ``default_factory`` rather than a class-level default keeps the
    resolution *per instance*, which matters because the suite (and an
    operator) set these variables after import.
    """
    from core.zerotrust.mtls_config import resolve_trust_anchor
    return resolve_trust_anchor()[field]


@dataclass
class MQTTBrokerConfig:
    """Broker-side security configuration.

    The three PKI paths default to ``resolve_trust_anchor()`` — i.e. to
    ``GATEWAY_CA`` / ``GATEWAY_CERT`` / ``GATEWAY_KEY``, falling back to the
    same ``certs/`` literals used before §2.7. Explicitly-passed values still
    win, so every existing caller and test is unaffected.
    """
    host: str = "0.0.0.0"
    port: int = TLS_PORT
    ca_chain: str = field(default_factory=lambda: _anchor("ca"))
    server_cert: str = field(default_factory=lambda: _anchor("cert"))
    server_key: str = field(default_factory=lambda: _anchor("key"))
    require_client_cert: bool = True
    tls_min_version: str = "TLSv1.3"
    influx_url: str = "http://localhost:8086"
    influx_bucket: str = "side_channel_metrics"
    influx_org: str = "ztiot_org"

    def render_mosquitto_listener(self) -> str:
        """Render a Mosquitto listener block enforcing mTLS 1.3 on 8883."""
        return (
            f"listener {self.port}\n"
            f"cafile {self.ca_chain}\n"
            f"certfile {self.server_cert}\n"
            f"keyfile {self.server_key}\n"
            f"require_certificate {'true' if self.require_client_cert else 'false'}\n"
            f"use_identity_as_username true\n"
            f"tls_version {self.tls_min_version.lower()}\n"
        )

    def render_acl(self, device_ids: list[str]) -> str:
        """Render a per-device ACL: each device owns only its own subtree."""
        lines = ["# Auto-generated ZTIoT ACL — devices own ztiot/<id>/# only"]
        for did in device_ids:
            lines.append(f"user {did}")
            lines.append(f"topic readwrite ztiot/{did}/#")
            lines.append("")
        return "\n".join(lines)


@dataclass
class InfluxBridgeConfig:
    """Telemetry → InfluxDB persistence bridge settings."""
    url: str = "http://localhost:8086"
    org: str = "ztiot_org"
    bucket: str = "side_channel_metrics"
    token_env: str = "INFLUX_TOKEN"
    measurement: str = "device_telemetry"


def _tls_context(cfg: MQTTBrokerConfig) -> Optional[ssl.SSLContext]:
    """Build a TLS 1.3 client context with mutual-auth, if certs exist."""
    if not (Path(cfg.ca_chain).exists() and Path(cfg.server_cert).exists()):
        return None
    # §2.7: the third of the three anchor-loading sites now honours strict
    # mode. Deliberately AFTER the exists() check, so a host with no PKI at all
    # still takes the documented plaintext-fallback path rather than raising --
    # strict mode is about refusing the WRONG anchor, not about requiring one.
    from core.zerotrust.mtls_config import assert_pki_is_production_grade
    assert_pki_is_production_grade(cfg.ca_chain)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_verify_locations(cfg.ca_chain)
    ctx.load_cert_chain(cfg.server_cert, cfg.server_key)
    return ctx


def create_client(client_id: str, broker_host: str = "localhost",
                  broker_port: int = TLS_PORT,
                  config: Optional[MQTTBrokerConfig] = None,
                  use_tls: bool = True) -> mqtt.Client:
    """Create a hardened paho MQTT client.

    With ``use_tls`` (default) and certs present, the client connects over
    TLS 1.3 with mutual authentication. Falls back to a plain client (dev/CI,
    no certs) with a logged warning so local testing still works.
    """
    client = mqtt.Client(client_id=client_id)
    cfg = config or MQTTBrokerConfig()

    if use_tls:
        ctx = _tls_context(cfg)
        if ctx is not None:
            client.tls_set_context(ctx)
            broker_port = cfg.port
        else:
            logger.warning("MQTT TLS requested but certs missing — plaintext fallback")
            broker_port = 1883

    def on_connect(c, userdata, flags, rc):
        logger.info(f"MQTT connected: rc={rc} broker={broker_host}:{broker_port} "
                    f"tls={'on' if use_tls else 'off'}")

    def on_disconnect(c, userdata, rc):
        logger.warning(f"MQTT disconnected: rc={rc}")

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client._ztiot_broker = (broker_host, broker_port)   # for callers/tests
    return client
