"""
Thread-safe serial I/O manager for Enttec DMX USB Pro compatible devices.

Wraps pyserial to communicate with the DIY Arduino Pro Micro that emulates the
Enttec DMX USB Pro API. All serial I/O is protected by a threading.Lock because
FastAPI async handlers may call this module from multiple threads via
asyncio.to_thread().

Frame format follows the Enttec DMX USB Pro protocol:
    0x7E [label(1)] [len_LSB(1)] [len_MSB(1)] [data(N)] 0xE7
"""

from __future__ import annotations

import threading
import time

import serial
import serial.tools.list_ports

from hardware.enttec_driver import (
    build_rdm_send_frame,
    build_dmx_send_frame,
    build_get_params_frame,
    parse_frame,
)
from config import ENTTEC_PORT, RDM_TIMEOUT

# Keywords used to prefer matching COM ports during auto-detection.
_PREFERRED_DESCRIPTIONS = ("Arduino", "USB Serial", "CDC", "CH340", "FTDI", "Enttec")

_BAUD_RATE = 115200  # Arduino CDC interface speed (NOT the 250000 DMX wire speed)
_EOF_BYTE = 0xE7     # Enttec frame end-of-frame byte
# _TIMEOUT is sourced from config.RDM_TIMEOUT at runtime (imported above)


class SerialNotFoundError(Exception):
    """Raised when no suitable COM port can be found for auto-detection."""
    pass


class SerialManager:
    """
    Thread-safe wrapper around pyserial for Enttec DMX USB Pro protocol I/O.

    Usage::

        mgr = SerialManager()
        port = mgr.open()          # auto-detect
        mgr.send_dmx(dmx_bytes)
        payload = mgr.send_rdm(rdm_packet)
        mgr.close()
    """

    def __init__(self) -> None:
        self._serial: serial.Serial | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Port discovery
    # ------------------------------------------------------------------

    def list_ports(self) -> list[str]:
        """
        Scan all COM ports and return a list of port names.

        Ports whose description contains any of the preferred keywords
        (Arduino, USB Serial, CDC, CH340, FTDI, Enttec) are returned first.
        If no port matches by description, all ports are returned.

        Does NOT open any port.
        """
        all_ports = list(serial.tools.list_ports.comports())

        preferred = [
            p.device
            for p in all_ports
            if any(kw in (p.description or "") for kw in _PREFERRED_DESCRIPTIONS)
        ]

        if preferred:
            return preferred

        return [p.device for p in all_ports]

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    def open(self, port: str | None = None) -> str:
        """
        Open a serial connection to the device.

        If *port* is ``None``, ``list_ports()`` is called and the first
        result is used (auto-detection).

        Args:
            port: COM port name (e.g. ``"COM3"`` or ``"/dev/ttyACM0"``),
                  or ``None`` to auto-detect.

        Returns:
            The name of the port that was opened.

        Raises:
            SerialNotFoundError: If no COM ports are found during auto-detection.
            serial.SerialException: If the port exists but cannot be opened.
        """
        if port is None:
            # Use the pinned port from config if one is set, otherwise auto-detect
            if ENTTEC_PORT is not None:
                port = ENTTEC_PORT
            else:
                candidates = self.list_ports()
                if not candidates:
                    raise SerialNotFoundError("No COM ports found. Is the device connected?")
                port = candidates[0]

        self._serial = serial.Serial(
            port=port,
            baudrate=_BAUD_RATE,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=RDM_TIMEOUT,
        )
        return port

    def close(self) -> None:
        """Close the serial port. Safe to call multiple times."""
        if self._serial is not None and self._serial.is_open:
            self._serial.close()

    def is_open(self) -> bool:
        """Return ``True`` if the serial port is currently open."""
        return self._serial is not None and self._serial.is_open

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _read_until_eof(self) -> bytes | None:
        """
        Read bytes from the serial port until 0xE7 (EOF) is seen or 200 ms
        have elapsed.

        Returns:
            The accumulated bytes (including 0xE7) if any data was received,
            or ``None`` if the buffer is empty at timeout.
        """
        buf = bytearray()
        deadline = time.monotonic() + RDM_TIMEOUT
        while time.monotonic() < deadline:
            b = self._serial.read(1)
            if b:
                buf.extend(b)
                if b[0] == _EOF_BYTE:
                    break
        return bytes(buf) if buf else None

    # ------------------------------------------------------------------
    # Protocol operations
    # ------------------------------------------------------------------

    def send_rdm(self, rdm_packet: bytes) -> bytes | None:
        """
        Send an RDM message and return the response payload.

        Builds an Enttec Label 11 frame, writes it to the serial port, then
        reads the response. The response is parsed and the payload bytes are
        returned.

        Args:
            rdm_packet: Raw RDM packet bytes.

        Returns:
            Response payload bytes on success, or ``None`` on timeout.
        """
        with self._lock:
            frame = build_rdm_send_frame(rdm_packet)
            self._serial.write(frame)

            raw = self._read_until_eof()
            if raw is None:
                return None

            _, payload = parse_frame(raw)
            return payload

    def send_dmx(self, dmx_data: bytes) -> None:
        """
        Send a DMX universe update. No response is expected.

        Builds an Enttec Label 6 frame (with DMX start code prepended) and
        writes it to the serial port.

        Args:
            dmx_data: Up to 512 bytes of DMX channel data.
        """
        with self._lock:
            frame = build_dmx_send_frame(dmx_data)
            self._serial.write(frame)

    def get_firmware_version(self) -> tuple[int, int] | None:
        """
        Query the device firmware version.

        Sends a Label 14 (Get Widget Parameters) frame and parses the
        response. The first two bytes of the response payload are the major
        and minor version numbers.

        Returns:
            ``(major, minor)`` version tuple, or ``None`` on timeout.
        """
        with self._lock:
            frame = build_get_params_frame()
            self._serial.write(frame)

            raw = self._read_until_eof()
            if raw is None:
                return None

            _, payload = parse_frame(raw)
            if len(payload) < 2:
                return None

            major = payload[0]
            minor = payload[1]
            return (major, minor)
