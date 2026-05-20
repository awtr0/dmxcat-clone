import asyncio

from fastapi import WebSocket


class WebSocketManager:
    def __init__(self):
        self.connections: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.connections.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.connections.discard(ws)

    async def broadcast(self, event: dict) -> None:
        """Send JSON to all connected clients. Remove dead connections silently."""
        dead = set()
        for ws in list(self.connections):
            try:
                await ws.send_json(event)
            except Exception:
                dead.add(ws)
        self.connections -= dead

    async def send_to(self, ws: WebSocket, event: dict) -> None:
        try:
            await ws.send_json(event)
        except Exception:
            self.disconnect(ws)
