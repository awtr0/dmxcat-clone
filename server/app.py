import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from hardware.serial_manager import SerialManager, SerialNotFoundError
from rdm.packet import generate_controller_uid
from server.websocket_manager import WebSocketManager
from server.routes.devices import router as devices_router
from server.routes.control import router as control_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ------------------------------------------------------------------ startup
    serial_manager = SerialManager()

    try:
        port = serial_manager.open()
        logger.info("Serial port opened: %s", port)

        fw = await asyncio.to_thread(serial_manager.get_firmware_version)
        if fw is None:
            logger.warning("Could not read firmware version from device.")
        else:
            logger.info("Firmware version: %d.%d", *fw)

    except SerialNotFoundError as exc:
        logger.warning(
            "No serial device found (%s). Server will start but /scan will return 503.",
            exc,
        )
    except Exception as exc:
        logger.warning(
            "Failed to open serial port (%s). Server will start but /scan will return 503.",
            exc,
        )

    app.state.serial = serial_manager
    app.state.ws_manager = WebSocketManager()
    app.state.devices: dict = {}
    app.state.src_uid = generate_controller_uid()
    app.state.scan_in_progress = False

    yield

    # ----------------------------------------------------------------- shutdown
    serial_manager.close()
    logger.info("Serial port closed.")


app = FastAPI(lifespan=lifespan)

app.include_router(devices_router, prefix="")
app.include_router(control_router, prefix="")


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await app.state.ws_manager.connect(ws)
    try:
        while True:
            await ws.receive_text()  # keep-alive; we only push server → client
    except WebSocketDisconnect:
        app.state.ws_manager.disconnect(ws)


# Mount static files LAST so it acts as a catch-all for the SPA
app.mount("/", StaticFiles(directory="static", html=True), name="static")
