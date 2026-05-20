"""
Enttec DMX USB Pro frame encoding and decoding.

Handles the low-level USB serial framing protocol for Enttec DMX USB Pro devices.
Frame format: 0x7E [label(1 byte)] [data_len_LSB(1 byte)] [data_len_MSB(1 byte)] [data(N bytes)] 0xE7
"""

from typing import Tuple


class EnttecFrameError(Exception):
    """Exception raised for Enttec frame encoding/decoding errors."""
    pass


def build_frame(label: int, data: bytes) -> bytes:
    """
    Build an Enttec frame with SOF, label, length, data, and EOF.

    Args:
        label: Label byte identifying the frame type
        data: Payload data

    Returns:
        Complete frame: 0x7E [label] [len_LSB] [len_MSB] [data] 0xE7
    """
    # Ensure data is bytes
    if not isinstance(data, bytes):
        data = bytes(data)

    # Calculate length in little-endian format (16-bit)
    data_len = len(data)
    len_lsb = data_len & 0xFF
    len_msb = (data_len >> 8) & 0xFF

    # Build frame: SOF + label + length (little-endian) + data + EOF
    frame = bytes([0x7E, label, len_lsb, len_msb]) + data + bytes([0xE7])
    return frame


def parse_frame(raw: bytes) -> Tuple[int, bytes]:
    """
    Parse an Enttec frame and extract label and payload.

    Validates:
    - SOF byte (0x7E) at start
    - EOF byte (0xE7) at end
    - Length field matches actual data length

    Args:
        raw: Raw frame bytes

    Returns:
        Tuple of (label, payload_data)

    Raises:
        EnttecFrameError: If frame is invalid (missing SOF/EOF, length mismatch, empty input)
    """
    # Check for empty input
    if not raw:
        raise EnttecFrameError("Empty input")

    # Check for SOF byte
    if raw[0] != 0x7E:
        raise EnttecFrameError(f"Missing SOF byte (0x7E), got 0x{raw[0]:02X}")

    # Check for EOF byte
    if raw[-1] != 0xE7:
        raise EnttecFrameError(f"Missing EOF byte (0xE7), got 0x{raw[-1]:02X}")

    # Minimum frame: SOF + label + len_LSB + len_MSB + EOF = 5 bytes
    if len(raw) < 5:
        raise EnttecFrameError(f"Frame too short: {len(raw)} bytes")

    # Extract label
    label = raw[1]

    # Extract length (little-endian, 16-bit)
    len_lsb = raw[2]
    len_msb = raw[3]
    data_len = len_lsb | (len_msb << 8)

    # Extract data (everything between length field and EOF)
    data = raw[4:-1]

    # Validate length matches actual data
    if len(data) != data_len:
        raise EnttecFrameError(
            f"Length mismatch: header says {data_len} bytes, but got {len(data)} bytes"
        )

    return (label, data)


def build_rdm_send_frame(rdm_packet: bytes) -> bytes:
    """
    Build an Enttec frame for sending an RDM message.

    Args:
        rdm_packet: RDM packet data

    Returns:
        Complete frame with label 11 (Send RDM message)
    """
    return build_frame(label=11, data=rdm_packet)


def build_dmx_send_frame(dmx_data: bytes) -> bytes:
    """
    Build an Enttec frame for sending DMX data.

    Prepends DMX start code (0x00) to the DMX data.

    Args:
        dmx_data: DMX channel data (512 bytes)

    Returns:
        Complete frame with label 6 (Send DMX) and DMX start code prepended
    """
    # Prepend DMX start code (0x00)
    payload = bytes([0x00]) + dmx_data
    return build_frame(label=6, data=payload)


def build_get_params_frame() -> bytes:
    """
    Build an Enttec frame for getting widget parameters.

    Used to read firmware version and other device parameters.

    Returns:
        Complete frame with label 14 (Get Widget Parameters) and empty data
    """
    return build_frame(label=14, data=b'')
