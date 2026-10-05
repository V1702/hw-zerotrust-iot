"""Network probes for verify_r1 — REAL connections, no mocks.

Each probe returns a JSON-able dict describing exactly what the peer did.
Run in-process (the gateway's own namespace = the management side) or inside a
device namespace:

    ip netns exec <ns> python -m deployment.r1.probes <probe> '<json args>'
"""
from __future__ import annotations

import json
import socket
import ssl
import sys
import threading
import time


def tcp(host: str, port: int, timeout: float = 2.0) -> dict:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return {"connected": True, "ms": round((time.perf_counter() - t0) * 1e3, 2)}
    except OSError as exc:
        return {"connected": False, "error": f"{type(exc).__name__}: {exc}",
                "ms": round((time.perf_counter() - t0) * 1e3, 2)}


def _mqtt_connect_packet(client_id: str, username: str | None = None,
                         password: str | None = None) -> bytes:
    """MQTT 3.1.1 CONNECT, built by hand so the probe has no client library
    between it and what the broker actually answered."""
    def s(x: bytes) -> bytes:
        return len(x).to_bytes(2, "big") + x
    flags = 0x02                                   # clean session
    payload = s(client_id.encode())
    if username is not None:
        flags |= 0x80
        payload += s(username.encode())
    if password is not None:
        flags |= 0x40
        payload += s(password.encode())
    var = s(b"MQTT") + bytes([4, flags]) + (30).to_bytes(2, "big")
    body = var + payload
    n, rem = len(body), b""
    while True:
        b, n = n % 128, n // 128
        rem += bytes([b | (0x80 if n else 0)])
        if not n:
            break
    return bytes([0x10]) + rem + body


CONNACK_RC = {0: "accepted", 1: "bad protocol", 2: "identifier rejected",
              3: "server unavailable", 4: "bad username or password",
              5: "not authorized"}


def mqtt_connect(host: str, port: int, ca: str, cert: str | None, key: str | None,
                 client_id: str, username: str | None = None,
                 password: str | None = None, timeout: float = 4.0) -> dict:
    """TLS (+ client cert) -> MQTT CONNECT -> read CONNACK.

    Distinguishes the three ways a connect can fail, which is the point:
    the TCP/network layer, the TLS layer (incl. a revoked client cert), and
    the MQTT auth layer (CONNACK rc 4/5)."""
    out: dict = {"host": host, "port": port, "client_cert": bool(cert),
                 "username": username is not None}
    t0 = time.perf_counter()
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=ca)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    if cert:
        ctx.load_cert_chain(cert, key)
    try:
        raw = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        out.update(layer="tcp", accepted=False, error=f"{type(exc).__name__}: {exc}")
        return out
    try:
        with ctx.wrap_socket(raw, server_hostname="broker") as tls:
            tls.settimeout(timeout)
            tls.sendall(_mqtt_connect_packet(client_id, username, password))
            data = b""
            while len(data) < 4:
                chunk = tls.recv(4 - len(data))
                if not chunk:
                    out.update(layer="tls-or-mqtt", accepted=False,
                               error="connection closed by broker before CONNACK")
                    return out
                data += chunk
            rc = data[3]
            out.update(layer="mqtt", accepted=rc == 0, connack_rc=rc,
                       connack=CONNACK_RC.get(rc, str(rc)))
    except ssl.SSLError as exc:
        out.update(layer="tls", accepted=False, error=f"SSLError: {exc.reason or exc}")
    except OSError as exc:
        out.update(layer="tls-or-mqtt", accepted=False,
                   error=f"{type(exc).__name__}: {exc}")
    out["ms"] = round((time.perf_counter() - t0) * 1e3, 2)
    return out


def mqtt_session(host: str, port: int, ca: str, cert: str, key: str,
                 client_id: str, username: str, password: str,
                 publish_topic: str, subscribe_topic: str,
                 timeout: float = 5.0) -> dict:
    """paho MQTT v5: connect, publish QoS1 (PUBACK reason code), subscribe
    (SUBACK reason code). v5 so a policy DENY is visible on the wire."""
    import paho.mqtt.client as mqtt
    from paho.mqtt.properties import Properties  # noqa: F401  (v5 support check)

    res: dict = {"connected": False}
    done = threading.Event()
    c = mqtt.Client(client_id=client_id, protocol=mqtt.MQTTv5)
    c.username_pw_set(username, password)
    c.tls_set(ca_certs=ca, certfile=cert, keyfile=key,
              tls_version=ssl.PROTOCOL_TLS_CLIENT)

    def on_connect(cl, ud, flags, rc, props=None):
        res["connect_rc"] = str(rc)
        res["connected"] = rc == 0
        if rc != 0:
            done.set()
            return
        cl.subscribe(subscribe_topic, qos=1)

    def on_subscribe(cl, ud, mid, rcs, props=None):
        res["suback"] = [str(r) for r in rcs]
        res["subscribe_granted"] = all(r.value < 0x80 for r in rcs)
        cl.publish(publish_topic, b"r1", qos=1)

    def on_publish(cl, ud, mid):
        done.set()

    c.on_connect, c.on_subscribe, c.on_publish = on_connect, on_subscribe, on_publish
    # paho 1.6 reports the PUBACK reason code only via the log; capture it.
    def on_log(cl, ud, level, buf):
        if "PUBACK" in buf:
            res.setdefault("puback_log", []).append(buf)
    c.on_log = on_log
    try:
        c.connect(host, port, keepalive=10)
    except (OSError, ssl.SSLError) as exc:
        res["error"] = f"{type(exc).__name__}: {exc}"
        return res
    c.loop_start()
    done.wait(timeout)
    c.loop_stop()
    c.disconnect()
    return res


def main() -> None:
    probe, args = sys.argv[1], json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    fn = {"tcp": tcp, "mqtt_connect": mqtt_connect, "mqtt_session": mqtt_session}[probe]
    print(json.dumps(fn(**args)))


if __name__ == "__main__":
    main()
