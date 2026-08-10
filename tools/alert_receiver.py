"""A receiving endpoint that stands in for the human's pager (P3).

The gate is "an alert that provably reaches a human, end to end". A human is not
scriptable, so what is proven here is the **transport leg**: a real HTTP POST
leaves ``SecurityAlerter``, crosses a socket, and is acknowledged 2xx and
persisted by a *separate* endpoint. Pointing that endpoint at a chat/e-mail
relay instead is a P4 configuration choice; nothing about the chain changes.

**This is stated as transport-level in the result and is not claimed as more.**

Runnable standalone::

    python tools/alert_receiver.py --port 8971 --out logs/alert_receipts.jsonl

or embedded in-process (what the P3 harness does), which is what lets the run
count *received* rather than *sent*.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class AlertReceiver:
    """A threaded HTTP endpoint that receipts alerts and records every one.

    Deliberately dumb: it accepts, it acknowledges, it appends. Any logic here
    would be logic the delivery proof depends on, and the point is to prove
    delivery, not to prove this.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 0,
                 out_path: str | Path | None = None,
                 status: int = 200):
        self.received: list[dict] = []
        self._out = Path(out_path) if out_path else None
        self._status = status
        receiver = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self):                      # noqa: N802
                length = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(length) if length else b""
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except Exception:                   # noqa: BLE001
                    payload = {"_unparseable": raw.decode("utf-8", "replace")}
                payload["_received_at"] = time.time()
                receiver.received.append(payload)
                if receiver._out is not None:
                    with open(receiver._out, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(payload) + "\n")
                self.send_response(receiver._status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

            def log_message(self, *args):           # silence stderr spam
                pass

        self._server = HTTPServer((host, port), _Handler)
        self.host, self.port = self._server.server_address[:2]
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/alert"

    def start(self) -> "AlertReceiver":
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def __enter__(self) -> "AlertReceiver":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()


if __name__ == "__main__":                          # pragma: no cover
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8971)
    ap.add_argument("--out", default="logs/alert_receipts.jsonl")
    args = ap.parse_args()

    rx = AlertReceiver(host=args.host, port=args.port, out_path=args.out)
    print(f"alert receiver listening on {rx.url}  ->  {args.out}")
    print(f"arm the gateway with:\n"
          f"  ZT_ALERT_WEBHOOK_URL={rx.url}\n"
          f"  ZT_ALERT_CHANNELS=webhook")
    try:
        rx.start()
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        rx.stop()
        print(f"\n{len(rx.received)} alert(s) received")
