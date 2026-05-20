"""
RDM High-Level Command Helpers

High-level wrappers for each supported RDM command. Each function builds the
appropriate packet, sends it via a SerialManager, parses the response, and
returns a typed result. Returns None or False on timeout or NACK — does NOT
raise exceptions for normal device failures.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from rdm.constants import (
    BROADCAST_UID,
    CC_DISC_COMMAND,
    CC_GET_COMMAND,
    CC_SET_COMMAND,
    DEVICE_INFO,
    DEVICE_LABEL,
    DISC_MUTE,
    DISC_UN_MUTE,
    DMX_PERSONALITY,
    DMX_START_ADDRESS,
    MANUFACTURER_LABEL,
    PERSONALITY_DESCRIPTION,
    RT_ACK,
    RT_NACK_REASON,
)
from rdm.packet import RDMChecksumError, RDMParseError, build_packet, parse_packet


# ---------------------------------------------------------------------------
# Dataclass
# ---------------------------------------------------------------------------

@dataclass
class DeviceInfo:
    dmx_start_address: int    # current DMX start address (1-512)
    current_personality: int  # current personality index (1-based)
    personality_count: int    # total number of personalities
    dmx_footprint: int        # number of DMX channels used


# ---------------------------------------------------------------------------
# Discovery helpers
# ---------------------------------------------------------------------------

def mute_device(serial, uid: bytes, src_uid: bytes, tn: int) -> bool:
    """
    Send DISC_MUTE to a specific UID.

    Returns True if any response was received (even garbled), False on timeout.
    """
    packet = build_packet(
        dest_uid=uid,
        src_uid=src_uid,
        tn=tn,
        cc=CC_DISC_COMMAND,
        pid=DISC_MUTE,
        pd=b'',
    )
    raw = serial.send_rdm(packet)
    return raw is not None


def unmute_all(serial, src_uid: bytes, tn: int) -> bool:
    """
    Send DISC_UN_MUTE to the broadcast UID.

    Fire-and-forget — no response is expected. Always returns True.
    """
    packet = build_packet(
        dest_uid=BROADCAST_UID,
        src_uid=src_uid,
        tn=tn,
        cc=CC_DISC_COMMAND,
        pid=DISC_UN_MUTE,
        pd=b'',
    )
    serial.send_rdm(packet)
    return True


# ---------------------------------------------------------------------------
# GET commands
# ---------------------------------------------------------------------------

def get_device_info(serial, uid: bytes, src_uid: bytes, tn: int) -> DeviceInfo | None:
    """
    GET DEVICE_INFO (PID 0x0060).

    Parses the 19-byte response PD and returns a DeviceInfo dataclass, or None
    on timeout, NACK, or a response that is too short.
    """
    packet = build_packet(
        dest_uid=uid,
        src_uid=src_uid,
        tn=tn,
        cc=CC_GET_COMMAND,
        pid=DEVICE_INFO,
        pd=b'',
    )
    raw = serial.send_rdm(packet)
    if raw is None:
        return None
    try:
        rdm_resp = parse_packet(raw)
    except (RDMParseError, RDMChecksumError):
        return None
    if rdm_resp.response_type == RT_NACK_REASON:
        return None
    pd = rdm_resp.pd
    if len(pd) < 19:
        return None
    dmx_footprint = struct.unpack_from('>H', pd, 10)[0]
    current_personality = pd[12]
    personality_count = pd[13]
    dmx_start_address = struct.unpack_from('>H', pd, 14)[0]
    return DeviceInfo(
        dmx_start_address=dmx_start_address,
        current_personality=current_personality,
        personality_count=personality_count,
        dmx_footprint=dmx_footprint,
    )


def get_device_label(serial, uid: bytes, src_uid: bytes, tn: int) -> str | None:
    """
    GET DEVICE_LABEL (PID 0x0082).

    Returns the UTF-8 decoded label string (up to 32 chars), or None on
    timeout, NACK, or decode error.
    """
    packet = build_packet(
        dest_uid=uid,
        src_uid=src_uid,
        tn=tn,
        cc=CC_GET_COMMAND,
        pid=DEVICE_LABEL,
        pd=b'',
    )
    raw = serial.send_rdm(packet)
    if raw is None:
        return None
    try:
        rdm_resp = parse_packet(raw)
    except (RDMParseError, RDMChecksumError):
        return None
    if rdm_resp.response_type == RT_NACK_REASON:
        return None
    try:
        return rdm_resp.pd.decode('utf-8')
    except UnicodeDecodeError:
        return None


def get_manufacturer_label(serial, uid: bytes, src_uid: bytes, tn: int) -> str | None:
    """
    GET MANUFACTURER_LABEL (PID 0x0081).

    Returns the decoded manufacturer label string, or None on
    timeout, NACK, or decode error.
    """
    packet = build_packet(
        dest_uid=uid,
        src_uid=src_uid,
        tn=tn,
        cc=CC_GET_COMMAND,
        pid=MANUFACTURER_LABEL,
        pd=b'',
    )
    raw = serial.send_rdm(packet)
    if raw is None:
        return None
    try:
        rdm_resp = parse_packet(raw)
    except (RDMParseError, RDMChecksumError):
        return None
    if rdm_resp.response_type == RT_NACK_REASON:
        return None
    try:
        return rdm_resp.pd.decode('utf-8')
    except UnicodeDecodeError:
        return None


def get_personality_description(
    serial,
    uid: bytes,
    personality_idx: int,
    src_uid: bytes,
    tn: int,
) -> str | None:
    """
    GET PERSONALITY_DESCRIPTION (PID 0x00E2) for a specific personality index.

    PD sent: 1-byte personality index.
    Response PD layout:
        byte 0     — personality index (echo)
        byte 1     — slot count
        bytes 2-34 — ASCII description

    Returns the description string, or None on timeout, NACK, short response,
    or decode error.
    """
    packet = build_packet(
        dest_uid=uid,
        src_uid=src_uid,
        tn=tn,
        cc=CC_GET_COMMAND,
        pid=PERSONALITY_DESCRIPTION,
        pd=bytes([personality_idx & 0xFF]),
    )
    raw = serial.send_rdm(packet)
    if raw is None:
        return None
    try:
        rdm_resp = parse_packet(raw)
    except (RDMParseError, RDMChecksumError):
        return None
    if rdm_resp.response_type == RT_NACK_REASON:
        return None
    pd = rdm_resp.pd
    if len(pd) < 3:
        return None
    try:
        return pd[2:].decode('ascii').rstrip('\x00')
    except UnicodeDecodeError:
        return None


# ---------------------------------------------------------------------------
# SET commands
# ---------------------------------------------------------------------------

def set_dmx_start_address(
    serial,
    uid: bytes,
    address: int,
    src_uid: bytes,
    tn: int,
) -> bool:
    """
    SET DMX_START_ADDRESS (PID 0x00F0).

    PD: 2-byte big-endian uint16 address.
    Returns True if the device responds with ACK, False on NACK or timeout.
    """
    packet = build_packet(
        dest_uid=uid,
        src_uid=src_uid,
        tn=tn,
        cc=CC_SET_COMMAND,
        pid=DMX_START_ADDRESS,
        pd=struct.pack('>H', address),
    )
    raw = serial.send_rdm(packet)
    if raw is None:
        return False
    try:
        rdm_resp = parse_packet(raw)
    except (RDMParseError, RDMChecksumError):
        return False
    return rdm_resp.response_type == RT_ACK


def set_dmx_personality(
    serial,
    uid: bytes,
    personality: int,
    src_uid: bytes,
    tn: int,
) -> bool:
    """
    SET DMX_PERSONALITY (PID 0x00E1).

    PD: 1-byte personality index.
    Returns True if the device responds with ACK, False on NACK or timeout.
    """
    packet = build_packet(
        dest_uid=uid,
        src_uid=src_uid,
        tn=tn,
        cc=CC_SET_COMMAND,
        pid=DMX_PERSONALITY,
        pd=bytes([personality & 0xFF]),
    )
    raw = serial.send_rdm(packet)
    if raw is None:
        return False
    try:
        rdm_resp = parse_packet(raw)
    except (RDMParseError, RDMChecksumError):
        return False
    return rdm_resp.response_type == RT_ACK
