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


def _rem_len(n: int) -> bytes:
    out = b""
    while True:
        b, n = n % 128, n // 128
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def _read_packet(tls) -> tuple[int, bytes]:
    """One MQTT packet: (type nibble, body). Raises ConnectionError on EOF."""
    def rd(k: int) -> bytes:
        b = b""
        while len(b) < k:
            c = tls.recv(k - len(b))
            if not c:
                raise ConnectionError("closed by broker")
            b += c
        return b
    h = rd(1)[0]
    mult, n = 1, 0
    while True:
        d = rd(1)[0]
        n += (d & 0x7F) * mult
        if not d & 0x80:
            break
        mult *= 128
    return h >> 4, rd(n) if n else b""


def mqtt_roundtrip(host: str, port: int, ca: str, cert: str | None, key: str | None,
                   client_id: str, topic: str, username: str | None = None,
                   password: str | None = None, server_hostname: str = "broker",
                   timeout: float = 6.0) -> dict:
    """APPLICATION-LAYER accept-good: TLS 1.3 + client cert -> CONNECT -> CONNACK 0 ->
    SUBSCRIBE <topic> QoS 0 -> SUBACK granted -> PUBLISH <topic> <nonce> -> the SAME
    nonce delivered back to this client. Raw MQTT 3.1.1, no client library.
    ``reached``: tcp | tls | connack | suback | roundtrip (the furthest layer passed);
    ``connack_seen`` False means the client was refused BEFORE CONNACK."""
    import os as _os
    out: dict = {"host": host, "port": port, "topic": topic, "reached": None,
                 "connack_seen": False, "roundtrip": False}
    t0 = time.perf_counter()
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=ca)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    if cert:
        ctx.load_cert_chain(cert, key)
    try:
        raw = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        out.update(error=f"{type(exc).__name__}: {exc}")
        return out
    out["reached"] = "tcp"
    nonce = _os.urandom(8).hex().encode()
    try:
        with ctx.wrap_socket(raw, server_hostname=server_hostname) as tls:
            tls.settimeout(timeout)
            tls.sendall(_mqtt_connect_packet(client_id, username, password))
            t, body = _read_packet(tls)
            out["reached"] = "tls"
            if t != 2:
                out["error"] = f"expected CONNACK, got packet type {t}"
                return out
            out["connack_seen"], out["connack_rc"] = True, body[1]
            out["connack"] = CONNACK_RC.get(body[1], str(body[1]))
            if body[1] != 0:
                return out
            out["reached"] = "connack"
            tb = topic.encode()
            sub = (1).to_bytes(2, "big") + len(tb).to_bytes(2, "big") + tb + b"\x00"
            tls.sendall(bytes([0x82]) + _rem_len(len(sub)) + sub)
            t, body = _read_packet(tls)
            if t != 9 or len(body) < 3 or body[2] >= 0x80:
                out["error"] = f"SUBACK refused: type {t} body {body.hex()}"
                return out
            out["reached"], out["suback"] = "suback", body[2]
            pub = len(tb).to_bytes(2, "big") + tb + nonce
            tls.sendall(bytes([0x30]) + _rem_len(len(pub)) + pub)
            deadline = time.time() + timeout
            while time.time() < deadline:
                t, body = _read_packet(tls)
                if t == 3:
                    tl = int.from_bytes(body[:2], "big")
                    if body[2:2 + tl] == tb and body[2 + tl:] == nonce:
                        out["reached"], out["roundtrip"] = "roundtrip", True
                        break
            tls.sendall(b"\xe0\x00")                   # DISCONNECT
    except ssl.SSLError as exc:
        out["error"] = f"SSLError: {exc.reason or exc}"
    except (OSError, ConnectionError) as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    out["accepted_app"] = out["roundtrip"]
    out["ms"] = round((time.perf_counter() - t0) * 1e3, 2)
    return out


def _open_session(host, port, ca, cert, key, client_id, username, password,
                  server_hostname, timeout):
    """-> (tls socket after CONNACK 0, out dict) or (None, out dict)."""
    out: dict = {"reached": None, "connack_seen": False}
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=ca)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    if cert:
        ctx.load_cert_chain(cert, key)
    try:
        raw = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
        return None, out
    out["reached"] = "tcp"
    try:
        tls = ctx.wrap_socket(raw, server_hostname=server_hostname)
        tls.settimeout(timeout)
        tls.sendall(_mqtt_connect_packet(client_id, username, password))
        t, body = _read_packet(tls)
    except ssl.SSLError as exc:
        out["error"] = f"SSLError: {exc.reason or exc}"
        return None, out
    except (OSError, ConnectionError) as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
        return None, out
    out["reached"] = "tls"
    if t != 2:
        out["error"] = f"expected CONNACK, got packet type {t}"
        return None, out
    out["connack_seen"], out["connack_rc"] = True, body[1]
    if body[1] != 0:
        out["error"] = f"CONNACK rc {body[1]}"
        tls.close()
        return None, out
    out["reached"] = "connack"
    return tls, out


def _subscribe(tls, topic: str) -> int | None:
    tb = topic.encode()
    sub = (1).to_bytes(2, "big") + len(tb).to_bytes(2, "big") + tb + b"\x00"
    tls.sendall(bytes([0x82]) + _rem_len(len(sub)) + sub)
    t, body = _read_packet(tls)
    return body[2] if t == 9 and len(body) >= 3 else None


def _publish(tls, topic: str, payload: bytes) -> None:
    tb = topic.encode()
    pub = len(tb).to_bytes(2, "big") + tb + payload
    tls.sendall(bytes([0x30]) + _rem_len(len(pub)) + pub)


def mqtt_listen_start(host, port, ca, cert, key, client_id, username, password, topic,
                      server_hostname="broker", timeout=8.0) -> dict:
    """Start an independent SUBSCRIBER in a thread; returns a handle whose ['wait'](nonce)
    reports whether exactly that payload arrived on <topic>."""
    tls, out = _open_session(host, port, ca, cert, key, client_id, username, password,
                             server_hostname, timeout)
    got: list = []
    if tls is not None:
        rc = _subscribe(tls, topic)
        out["suback"] = rc
        if rc is None or rc >= 0x80:
            out["error"] = f"listener SUBACK refused ({rc})"
            tls.close()
            tls = None

    def loop():
        try:
            while True:
                t, body = _read_packet(tls)
                if t == 3:
                    tl = int.from_bytes(body[:2], "big")
                    got.append((body[2:2 + tl].decode(errors="replace"), body[2 + tl:]))
        except Exception:                                    # noqa: BLE001 -- closed
            pass
    if tls is not None:
        threading.Thread(target=loop, daemon=True).start()

    def wait(nonce: bytes, wait_s: float = 5.0) -> dict:
        t0 = time.time()
        while time.time() - t0 < wait_s:
            if any(p == nonce for _t, p in got):
                break
            time.sleep(0.05)
        if tls is not None:
            try:
                tls.sendall(b"\xe0\x00")
                tls.close()
            except OSError:
                pass
        return {**out, "subscribed": tls is not None, "received_nonce": any(p == nonce for _t, p in got),
                "messages": len(got)}
    return {"wait": wait, "ready": tls is not None, "out": out}


def mqtt_pub_sub_check(host: str, port: int, ca: str, cert: str | None, key: str | None,
                       client_id: str, username: str | None, password: str | None,
                       sub_topic: str, pub_topic: str, nonce_hex: str,
                       server_hostname: str = "broker", timeout: float = 6.0) -> dict:
    """The device side: CONNACK 0 -> SUBSCRIBE <sub_topic> (SUBACK granted) -> PUBLISH
    <pub_topic> <nonce>. Delivery is confirmed by an independent subscriber."""
    tls, out = _open_session(host, port, ca, cert, key, client_id, username, password,
                             server_hostname, timeout)
    if tls is None:
        return out
    try:
        rc = _subscribe(tls, sub_topic)
        out["suback"] = rc
        if rc is None or rc >= 0x80:
            out["error"] = f"SUBACK refused ({rc})"
            return out
        out["reached"] = "suback"
        _publish(tls, pub_topic, bytes.fromhex(nonce_hex))
        out["reached"] = "published"
        time.sleep(0.3)
        tls.sendall(b"\xe0\x00")
    except (OSError, ConnectionError) as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        tls.close()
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
    fn = {"tcp": tcp, "mqtt_connect": mqtt_connect, "mqtt_session": mqtt_session,
          "mqtt_roundtrip": mqtt_roundtrip, "mqtt_pub_sub_check": mqtt_pub_sub_check}[probe]
    print(json.dumps(fn(**args)))


if __name__ == "__main__":
    main()
