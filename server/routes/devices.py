import asyncio
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from rdm.discovery import discover_all_devices
from rdm.commands import (
    get_device_info,
    get_device_label,
    get_manufacturer_label,
    get_personality_description,
)

logger = logging.getLogger(__name__)

router = APIRouter()


def _uid_to_hex(uid: bytes) -> str:
    """Convert a 6-byte UID to a 12-character uppercase hex string."""
    return uid.hex().upper()


async def _run_scan(request: Request) -> None:
    """
    Background task: discover RDM devices and enrich each one.

    Broadcasts scan_progress during discovery, device_updated as each
    device is enriched, and scan_complete when done.
    """
    serial = request.app.state.serial
    src_uid = request.app.state.src_uid
    ws_manager = request.app.state.ws_manager

    found_uids: list[bytes] = []

    # Capture the running loop *before* entering the worker thread so that
    # get_running_loop() (which only works on the async thread) is not called
    # from inside the blocking thread.
    loop = asyncio.get_running_loop()

    def _progress_callback(found_count: int) -> None:
        # Called synchronously from the discovery thread; schedule broadcast on
        # the event loop using the thread-safe call_soon_threadsafe.
        event = {"type": "scan_progress", "found": found_count, "stage": "discovery"}
        loop.call_soon_threadsafe(
            loop.create_task, ws_manager.broadcast(event)
        )

    try:
        found_uids = await asyncio.to_thread(
            discover_all_devices, serial, src_uid, _progress_callback
        )
    except Exception as exc:
        logger.exception("Error during RDM discovery: %s", exc)
        await ws_manager.broadcast({"type": "error", "uid": "", "message": str(exc)})
        return

    # Enrich each device sequentially
    tn = [0]

    for uid_bytes in found_uids:
        uid_hex = _uid_to_hex(uid_bytes)

        await ws_manager.broadcast(
            {"type": "scan_progress", "found": len(found_uids), "stage": "enriching"}
        )

        try:
            # All blocking RDM calls go through asyncio.to_thread
            device_info = await asyncio.to_thread(
                get_device_info, serial, uid_bytes, src_uid, tn[0] % 256
            )
            tn[0] += 1

            label = await asyncio.to_thread(
                get_device_label, serial, uid_bytes, src_uid, tn[0] % 256
            )
            tn[0] += 1

            manufacturer = await asyncio.to_thread(
                get_manufacturer_label, serial, uid_bytes, src_uid, tn[0] % 256
            )
            tn[0] += 1

            personalities: list[str] = []
            if device_info is not None:
                for idx in range(1, device_info.personality_count + 1):
                    desc = await asyncio.to_thread(
                        get_personality_description,
                        serial,
                        uid_bytes,
                        idx,
                        src_uid,
                        tn[0] % 256,
                    )
                    tn[0] += 1
                    personalities.append(desc if desc is not None else f"Personality {idx}")

            device = {
                "uid": uid_hex,
                "label": label or "",
                "manufacturer": manufacturer or "",
                "address": device_info.dmx_start_address if device_info else 0,
                "footprint": device_info.dmx_footprint if device_info else 0,
                "current_personality": device_info.current_personality if device_info else 0,
                "personality_count": device_info.personality_count if device_info else 0,
                "personalities": personalities,
            }

            request.app.state.devices[uid_hex] = device

            await ws_manager.broadcast(
                {
                    "type": "device_updated",
                    "uid": uid_hex,
                    "field": "all",
                    "value": device,
                }
            )

        except Exception as exc:
            logger.exception("Error enriching device %s: %s", uid_hex, exc)
            await ws_manager.broadcast(
                {"type": "error", "uid": uid_hex, "message": str(exc)}
            )

    await ws_manager.broadcast(
        {"type": "scan_complete", "devices": list(request.app.state.devices.values())}
    )
    request.app.state.scan_in_progress = False


@router.post("/scan")
async def scan(request: Request):
    """Start RDM discovery in the background. Returns 200 immediately."""
    if request.app.state.scan_in_progress:
        return JSONResponse(status_code=409, content={"error": "Scan already in progress"})

    if not request.app.state.serial.is_open():
        return JSONResponse(
            status_code=503,
            content={"error": "Serial port not open. Is the device connected?"},
        )

    request.app.state.scan_in_progress = True
    asyncio.create_task(_run_scan(request))
    return {"status": "started"}


@router.get("/devices")
async def get_devices(request: Request):
    """Return the current device registry as a list."""
    return list(request.app.state.devices.values())
