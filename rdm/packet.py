"""
RDM Packet Builder/Parser

Implements ANSI E1.20 RDM packet assembly, parsing, and checksum validation.
Also handles DISC_UNIQUE_BRANCH collision-detection response decoding.
"""

import os
import struct
from dataclasses import dataclass

from rdm.constants import START_CODE_RDM, SUB_START_CODE


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class RDMChecksumError(Exception):
    """Raised when an RDM packet fails its checksum verification."""


class RDMParseError(Exception):
    """Raised when an RDM packet is structurally malformed."""


class RDMDiscoveryError(Exception):
    """Raised when a DISC_UNIQUE_BRANCH response cannot be decoded."""


# ---------------------------------------------------------------------------
# Dataclass
# ---------------------------------------------------------------------------

@dataclass
class RDMPacket:
    dest_uid: bytes        # 6 bytes
    src_uid: bytes         # 6 bytes
    tn: int                # transaction number (0-255)
    response_type: int     # byte 16 (port_id for commands, response type for responses)
    message_count: int     # byte 17
    sub_device: int        # bytes 18-19
    cc: int                # command class
    pid: int               # parameter ID
    pdl: int               # parameter data length
    pd: bytes              # parameter data


# ---------------------------------------------------------------------------
# Core helpers
# ---------------------------------------------------------------------------

def checksum(data: bytes) -> int:
    """Return the sum of all bytes in *data*, truncated to a uint16."""
    return sum(data) & 0xFFFF


# ---------------------------------------------------------------------------
# Packet builder
# ---------------------------------------------------------------------------

def build_packet(
    dest_uid: bytes,
    src_uid: bytes,
    tn: int,
    cc: int,
    pid: int,
    pd: bytes = b'',
    port_id: int = 1,
    sub_device: int = 0,
) -> bytes:
    """
    Assemble a complete RDM packet including checksum.

    Parameters
    ----------
    dest_uid    : 6-byte destination UID
    src_uid     : 6-byte source UID
    tn          : transaction number (0-255)
    cc          : command class
    pid         : parameter ID
    pd          : parameter data (0-231 bytes)
    port_id     : port ID / response type byte (default 1 for controller commands)
    sub_device  : sub-device number (default 0 = root device)

    Returns
    -------
    bytes — the full RDM packet including the 2-byte checksum at the end.
    """
    if len(dest_uid) != 6:
        raise RDMParseError(f"dest_uid must be 6 bytes, got {len(dest_uid)}")
    if len(src_uid) != 6:
        raise RDMParseError(f"src_uid must be 6 bytes, got {len(src_uid)}")
    if len(pd) > 231:
        raise RDMParseError(f"Parameter data too long: {len(pd)} bytes (max 231)")

    pdl = len(pd)
    # Message length = header (24 bytes) + PDL + checksum (2 bytes)
    msg_len = 24 + pdl + 2

    # The message length field is a single byte; for PDL > 229 the value wraps
    # mod 256 (as per the ANSI E1.20 field width).  Receivers must use the PDL
    # field to determine the actual data extent, not rely on a non-wrapping
    # message length.
    header = struct.pack(
        '>BB B 6s 6s BBB HB HB',
        START_CODE_RDM,      # byte 0
        SUB_START_CODE,      # byte 1
        msg_len & 0xFF,      # byte 2 — stored mod 256
        dest_uid,            # bytes 3-8
        src_uid,             # bytes 9-14
        tn & 0xFF,           # byte 15 — transaction number
        port_id & 0xFF,      # byte 16 — port ID / response type
        0,                   # byte 17 — message count (always 0 for controller)
        sub_device,          # bytes 18-19 — sub-device (big-endian uint16)
        cc & 0xFF,           # byte 20 — command class
        pid,                 # bytes 21-22 — PID (big-endian uint16)
        pdl,                 # byte 23 — PDL
    )

    body = header + pd
    csum = checksum(body)
    return body + struct.pack('>H', csum)


# ---------------------------------------------------------------------------
# Packet parser
# ---------------------------------------------------------------------------

def parse_packet(raw: bytes) -> RDMPacket:
    """
    Parse a raw byte string into an RDMPacket dataclass.

    Raises
    ------
    RDMParseError      — packet too short, wrong start codes, or truncated PDL
    RDMChecksumError   — checksum mismatch
    """
    # Minimum packet: 24-byte header + 0-byte PDL + 2-byte checksum = 26 bytes
    if len(raw) < 26:
        raise RDMParseError(
            f"Packet too short: {len(raw)} bytes (minimum is 26)"
        )

    if raw[0] != START_CODE_RDM:
        raise RDMParseError(
            f"Invalid start code: 0x{raw[0]:02X} (expected 0x{START_CODE_RDM:02X})"
        )

    if raw[1] != SUB_START_CODE:
        raise RDMParseError(
            f"Invalid sub-start code: 0x{raw[1]:02X} (expected 0x{SUB_START_CODE:02X})"
        )

    # The PDL field is authoritative for determining actual packet extent.
    # The message length field (byte 2) is a single byte and may wrap for large
    # PDLs (PDL > 229 gives msg_len > 255).  We therefore read PDL first and
    # derive the true message length from it.
    pdl = raw[23]
    true_msg_len = 24 + pdl + 2   # header + pd + checksum

    if len(raw) < true_msg_len:
        raise RDMParseError(
            f"Buffer shorter than derived message length: "
            f"have {len(raw)} bytes, need {true_msg_len} "
            f"(PDL={pdl})"
        )

    # Validate the stored message-length byte is consistent (mod 256)
    stored_msg_len = raw[2]
    if stored_msg_len != (true_msg_len & 0xFF):
        raise RDMParseError(
            f"Message length field inconsistent with PDL: "
            f"stored 0x{stored_msg_len:02X}, PDL implies 0x{true_msg_len & 0xFF:02X}"
        )

    # Checksum covers bytes 0 .. true_msg_len-3
    payload = raw[:true_msg_len - 2]
    declared_csum = struct.unpack_from('>H', raw, true_msg_len - 2)[0]
    computed_csum = checksum(payload)

    if computed_csum != declared_csum:
        raise RDMChecksumError(
            f"Checksum mismatch: computed 0x{computed_csum:04X}, "
            f"packet says 0x{declared_csum:04X}"
        )

    dest_uid = raw[3:9]
    src_uid = raw[9:15]
    tn = raw[15]
    response_type = raw[16]
    message_count = raw[17]
    sub_device = struct.unpack_from('>H', raw, 18)[0]
    cc = raw[20]
    pid = struct.unpack_from('>H', raw, 21)[0]

    pd = raw[24:24 + pdl]

    return RDMPacket(
        dest_uid=dest_uid,
        src_uid=src_uid,
        tn=tn,
        response_type=response_type,
        message_count=message_count,
        sub_device=sub_device,
        cc=cc,
        pid=pid,
        pdl=pdl,
        pd=pd,
    )


# ---------------------------------------------------------------------------
# DISC_UNIQUE_BRANCH response decoder
# ---------------------------------------------------------------------------

def decode_disc_response(raw: bytes) -> bytes:
    """
    Decode a DISC_UNIQUE_BRANCH collision-detection response.

    The response is NOT a standard RDM packet. Its structure is:
      - 0 to 7 bytes of 0xFE preamble
      - 1 byte 0xAA separator
      - 12 encoded UID bytes  (each original byte → 2 bytes)
      - 4 encoded checksum bytes (2-byte checksum → 4 bytes)

    Encoding: byte B → (B | 0xAA), (B | 0x55)
    Decoding: decoded[i] = encoded[2i] & encoded[2i+1]

    Parameters
    ----------
    raw : raw bytes received from the bus

    Returns
    -------
    bytes — 6-byte UID

    Raises
    ------
    RDMDiscoveryError — preamble/separator not found, encoded block too short,
                        or checksum mismatch
    """
    # Locate the 0xAA separator (skip over 0xFE preamble bytes)
    sep_idx = -1
    for i, b in enumerate(raw):
        if b == 0xAA:
            sep_idx = i
            break
        if b != 0xFE:
            raise RDMDiscoveryError(
                f"Unexpected byte 0x{b:02X} before 0xAA separator "
                f"(expected 0xFE preamble or 0xAA separator)"
            )

    if sep_idx == -1:
        raise RDMDiscoveryError("0xAA separator not found in DISC response")

    if sep_idx > 7:
        raise RDMDiscoveryError(
            f"Preamble too long: {sep_idx} bytes (max 7)"
        )

    encoded = raw[sep_idx + 1:]  # everything after the separator

    # 12 encoded UID bytes + 4 encoded checksum bytes = 16 bytes minimum
    if len(encoded) < 16:
        raise RDMDiscoveryError(
            f"Encoded block too short: {len(encoded)} bytes (need 16)"
        )

    # Decode by ANDing adjacent pairs
    def _decode_pairs(data: bytes, count: int) -> bytes:
        result = bytearray()
        for i in range(count):
            result.append(data[2 * i] & data[2 * i + 1])
        return bytes(result)

    uid = _decode_pairs(encoded, 6)           # first 12 bytes → 6-byte UID
    csum_bytes = _decode_pairs(encoded[12:], 2)  # next 4 bytes → 2-byte checksum

    declared_csum = struct.unpack('>H', csum_bytes)[0]
    computed_csum = checksum(uid)

    if computed_csum != declared_csum:
        raise RDMDiscoveryError(
            f"DISC response checksum mismatch: "
            f"computed 0x{computed_csum:04X}, declared 0x{declared_csum:04X}"
        )

    return uid


# ---------------------------------------------------------------------------
# Controller UID generator
# ---------------------------------------------------------------------------

def generate_controller_uid() -> bytes:
    """
    Generate a random 6-byte controller UID.

    Uses manufacturer ID 0x7FF0 (development/prototype), followed by
    4 random bytes as the device ID.

    Returns
    -------
    bytes — 6-byte UID
    """
    return b'\x7f\xf0' + os.urandom(4)
