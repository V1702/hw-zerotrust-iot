"""WebSocket real-time alert feed."""
import asyncio
import json
from loguru import logger

try:
    from fastapi import WebSocket
    FASTAPI_AVAILABLE = True
except ImportError:
    FASTAPI_AVAILABLE = False


class RealtimeFeed:
    def __init__(self):
        self._connections: list = []

    async def connect(self, websocket):
        await websocket.accept()
        self._connections.append(websocket)
        logger.info(f"WebSocket client connected: {len(self._connections)} total")

    async def disconnect(self, websocket):
        self._connections.remove(websocket)

    async def broadcast(self, event: dict):
        msg = json.dumps(event)
        dead = []
        for ws in self._connections:
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._connections.remove(ws)
