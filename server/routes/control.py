import asyncio
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator

from rdm.commands import (
    set_dmx_start_address,
    set_dmx_personality,
    get_device_info,
    get_personality_description,
)

logger = logging.getLogger(__name__)

router = APIRouter()


class AddressBody(BaseModel):
    address: int

    @field_validator("address")
    @classmethod
    def validate_address(cls, v: int) -> int:
        if not (1 <= v <= 512):
            raise ValueError("address must be between 1 and 512")
        return v


class PersonalityBody(BaseModel):
    personality: int

    @field_validator("personality")
    @classmethod
    def validate_personality(cls, v: int) -> int:
        if v < 1 or v > 255:
            raise ValueError("personality must be between 1 and 255")
        return v


def _hex_to_uid(uid_hex: str) -> bytes:
    """Convert a 12-character hex string back to 6-byte UID."""
    b = bytes.fromhex(uid_hex)
    if len(b) != 6:
        raise ValueError(f"UID must be 12 hex characters, got {len(uid_hex)}")
    return b


@router.post("/device/{uid}/address")
async def set_address(uid: str, body: AddressBody, request: Request):
    """Set the DMX start address for a device."""
    serial = request.app.state.serial
    src_uid = request.app.state.src_uid
    ws_manager = request.app.state.ws_manager

    if not serial.is_open():
        return JSONResponse(
            status_code=503,
            content={"error": "Serial port not open."},
        )

    if uid not in request.app.state.devices:
        return JSONResponse(status_code=404, content={"error": f"Device {uid} not found."})

    try:
        uid_bytes = _hex_to_uid(uid)
    except ValueError:
        return JSONResponse(status_code=422, content={"error": "Invalid UID format."})

    tn = 0  # single command; transaction number not critical here
    try:
        ok = await asyncio.to_thread(
            set_dmx_start_address, serial, uid_bytes, body.address, src_uid, tn
        )
    except Exception as exc:
        logger.exception("Error setting address for %s: %s", uid, exc)
        return JSONResponse(status_code=500, content={"error": str(exc)})

    if not ok:
        return JSONResponse(
            status_code=500,
            content={"error": "Device did not acknowledge the address change (NACK or timeout)."},
        )

    # Update registry
    request.app.state.devices[uid]["address"] = body.address

    await ws_manager.broadcast(
        {"type": "device_updated", "uid": uid, "field": "address", "value": body.address}
    )

    return {"ok": True}


@router.post("/device/{uid}/personality")
async def set_personality(uid: str, body: PersonalityBody, request: Request):
    """Set the DMX personality for a device and re-fetch device info."""
    serial = request.app.state.serial
    src_uid = request.app.state.src_uid
    ws_manager = request.app.state.ws_manager

    if not serial.is_open():
        return JSONResponse(
            status_code=503,
            content={"error": "Serial port not open."},
        )

    if uid not in request.app.state.devices:
        return JSONResponse(status_code=404, content={"error": f"Device {uid} not found."})

    try:
        uid_bytes = _hex_to_uid(uid)
    except ValueError:
        return JSONResponse(status_code=422, content={"error": "Invalid UID format."})

    tn = 0
    try:
        ok = await asyncio.to_thread(
            set_dmx_personality, serial, uid_bytes, body.personality, src_uid, tn
        )
    except Exception as exc:
        logger.exception("Error setting personality for %s: %s", uid, exc)
        return JSONResponse(status_code=500, content={"error": str(exc)})

    if not ok:
        return JSONResponse(
            status_code=500,
            content={"error": "Device did not acknowledge the personality change (NACK or timeout)."},
        )

    # Re-fetch DEVICE_INFO since personality changes footprint
    try:
        device_info = await asyncio.to_thread(
            get_device_info, serial, uid_bytes, src_uid, tn + 1
        )
    except Exception as exc:
        logger.exception("Error re-fetching device info for %s: %s", uid, exc)
        return JSONResponse(status_code=500, content={"error": str(exc)})

    if device_info is not None:
        request.app.state.devices[uid]["address"] = device_info.dmx_start_address
        request.app.state.devices[uid]["footprint"] = device_info.dmx_footprint
        request.app.state.devices[uid]["current_personality"] = device_info.current_personality
        request.app.state.devices[uid]["personality_count"] = device_info.personality_count

        # Re-fetch personality descriptions in case they changed
        personalities: list[str] = []
        for idx in range(1, device_info.personality_count + 1):
            desc = await asyncio.to_thread(
                get_personality_description,
                serial,
                uid_bytes,
                idx,
                src_uid,
                (tn + 2 + idx) % 256,
            )
            personalities.append(desc if desc is not None else f"Personality {idx}")
        request.app.state.devices[uid]["personalities"] = personalities

    await ws_manager.broadcast(
        {
            "type": "device_updated",
            "uid": uid,
            "field": "personality",
            "value": body.personality,
        }
    )

    return {"ok": True}
