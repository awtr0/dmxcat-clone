"""
Unit tests for SerialManager.

All serial.Serial and serial.tools.list_ports interactions are mocked so the
tests run without hardware attached.
"""

from __future__ import annotations

import threading
import time
from unittest.mock import MagicMock, patch, call

import pytest

from hardware.serial_manager import SerialManager, SerialNotFoundError
from hardware.enttec_driver import (
    build_rdm_send_frame,
    build_dmx_send_frame,
    build_get_params_frame,
    build_frame,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_port(device: str, description: str) -> MagicMock:
    """Create a mock ListPortInfo object."""
    port = MagicMock()
    port.device = device
    port.description = description
    return port


# ---------------------------------------------------------------------------
# list_ports()
# ---------------------------------------------------------------------------

class TestListPorts:
    """Tests for SerialManager.list_ports()."""

    def test_returns_all_ports_when_none_preferred(self):
        """If no port description matches, all ports are returned."""
        ports = [
            _make_port("COM1", "Generic Serial"),
            _make_port("COM2", "Unknown Device"),
        ]
        with patch("serial.tools.list_ports.comports", return_value=ports):
            mgr = SerialManager()
            result = mgr.list_ports()
        assert result == ["COM1", "COM2"]

    def test_prefers_arduino_description(self):
        """Ports with 'Arduino' in description come back, generic ones do not."""
        ports = [
            _make_port("COM1", "Generic Serial"),
            _make_port("COM3", "Arduino Leonardo"),
        ]
        with patch("serial.tools.list_ports.comports", return_value=ports):
            mgr = SerialManager()
            result = mgr.list_ports()
        assert result == ["COM3"]
        assert "COM1" not in result

    def test_prefers_usb_serial_description(self):
        ports = [_make_port("COM4", "USB Serial Port")]
        with patch("serial.tools.list_ports.comports", return_value=ports):
            result = SerialManager().list_ports()
        assert result == ["COM4"]

    def test_prefers_cdc_description(self):
        ports = [_make_port("/dev/ttyACM0", "USB CDC Device")]
        with patch("serial.tools.list_ports.comports", return_value=ports):
            result = SerialManager().list_ports()
        assert result == ["/dev/ttyACM0"]

    def test_prefers_ch340_description(self):
        ports = [_make_port("COM5", "CH340 USB to Serial")]
        with patch("serial.tools.list_ports.comports", return_value=ports):
            result = SerialManager().list_ports()
        assert result == ["COM5"]

    def test_prefers_ftdi_description(self):
        ports = [_make_port("COM6", "FTDI FT232R USB UART")]
        with patch("serial.tools.list_ports.comports", return_value=ports):
            result = SerialManager().list_ports()
        assert result == ["COM6"]

    def test_prefers_enttec_description(self):
        ports = [_make_port("COM7", "Enttec DMX USB Pro")]
        with patch("serial.tools.list_ports.comports", return_value=ports):
            result = SerialManager().list_ports()
        assert result == ["COM7"]

    def test_returns_multiple_preferred_ports(self):
        """Multiple preferred ports are all returned."""
        ports = [
            _make_port("COM1", "Generic Serial"),
            _make_port("COM2", "Arduino Uno"),
            _make_port("COM3", "CH340 USB Device"),
        ]
        with patch("serial.tools.list_ports.comports", return_value=ports):
            result = SerialManager().list_ports()
        assert set(result) == {"COM2", "COM3"}

    def test_returns_empty_list_when_no_ports(self):
        with patch("serial.tools.list_ports.comports", return_value=[]):
            result = SerialManager().list_ports()
        assert result == []

    def test_description_is_none_treated_as_empty(self):
        """Ports with description=None should not crash and should not be preferred."""
        ports = [
            _make_port("COM1", None),
            _make_port("COM2", "Arduino Pro Micro"),
        ]
        with patch("serial.tools.list_ports.comports", return_value=ports):
            result = SerialManager().list_ports()
        assert result == ["COM2"]


# ---------------------------------------------------------------------------
# open()
# ---------------------------------------------------------------------------

class TestOpen:
    """Tests for SerialManager.open()."""

    def test_open_raises_when_no_ports(self):
        """SerialNotFoundError raised when auto-detect finds nothing."""
        with patch("serial.tools.list_ports.comports", return_value=[]):
            mgr = SerialManager()
            with pytest.raises(SerialNotFoundError):
                mgr.open()

    def test_open_auto_detects_first_preferred_port(self):
        """Auto-detect picks the first port returned by list_ports()."""
        ports = [_make_port("COM3", "Arduino Leonardo")]
        mock_serial = MagicMock()

        with patch("serial.tools.list_ports.comports", return_value=ports), \
             patch("serial.Serial", return_value=mock_serial) as mock_cls:
            mgr = SerialManager()
            returned_port = mgr.open()

        assert returned_port == "COM3"
        mock_cls.assert_called_once_with(
            port="COM3",
            baudrate=115200,
            bytesize=8,
            parity="N",
            stopbits=1,
            timeout=0.2,
        )

    def test_open_explicit_port(self):
        """Explicit port name is used directly without calling list_ports()."""
        mock_serial = MagicMock()
        with patch("serial.Serial", return_value=mock_serial) as mock_cls, \
             patch("serial.tools.list_ports.comports") as mock_comports:
            mgr = SerialManager()
            returned_port = mgr.open(port="COM9")

        assert returned_port == "COM9"
        mock_comports.assert_not_called()
        mock_cls.assert_called_once()
        assert mock_cls.call_args.kwargs["port"] == "COM9"

    def test_open_uses_115200_baud(self):
        """Connection always uses 115200 baud."""
        ports = [_make_port("COM1", "Arduino")]
        with patch("serial.tools.list_ports.comports", return_value=ports), \
             patch("serial.Serial") as mock_cls:
            SerialManager().open()
        assert mock_cls.call_args.kwargs["baudrate"] == 115200

    def test_open_propagates_serial_exception(self):
        """serial.SerialException from pyserial is not swallowed."""
        import serial as _serial
        ports = [_make_port("COM1", "Arduino")]
        with patch("serial.tools.list_ports.comports", return_value=ports), \
             patch("serial.Serial", side_effect=_serial.SerialException("busy")):
            with pytest.raises(_serial.SerialException):
                SerialManager().open()


# ---------------------------------------------------------------------------
# close() / is_open()
# ---------------------------------------------------------------------------

class TestCloseAndIsOpen:
    """Tests for SerialManager.close() and is_open()."""

    def _open_with_mock(self) -> tuple[SerialManager, MagicMock]:
        mock_serial = MagicMock()
        mock_serial.is_open = True
        ports = [_make_port("COM1", "Arduino")]
        with patch("serial.tools.list_ports.comports", return_value=ports), \
             patch("serial.Serial", return_value=mock_serial):
            mgr = SerialManager()
            mgr.open()
        return mgr, mock_serial

    def test_is_open_true_after_open(self):
        mgr, mock_serial = self._open_with_mock()
        assert mgr.is_open() is True

    def test_is_open_false_before_open(self):
        mgr = SerialManager()
        assert mgr.is_open() is False

    def test_close_calls_serial_close(self):
        mgr, mock_serial = self._open_with_mock()
        mgr.close()
        mock_serial.close.assert_called_once()

    def test_close_idempotent(self):
        """close() must not raise when called multiple times."""
        mgr, mock_serial = self._open_with_mock()
        mgr.close()
        mock_serial.is_open = False  # simulate port actually closed now
        mgr.close()  # should not raise

    def test_is_open_after_close(self):
        mgr, mock_serial = self._open_with_mock()
        mgr.close()
        mock_serial.is_open = False
        assert mgr.is_open() is False


# ---------------------------------------------------------------------------
# send_rdm()
# ---------------------------------------------------------------------------

class TestSendRdm:
    """Tests for SerialManager.send_rdm()."""

    def _make_manager(self) -> tuple[SerialManager, MagicMock]:
        """Return a SerialManager with a mocked serial port already open."""
        mock_serial = MagicMock()
        mock_serial.is_open = True
        mgr = SerialManager()
        mgr._serial = mock_serial
        return mgr, mock_serial

    def test_builds_and_writes_correct_frame(self):
        """send_rdm() must write the Label 11 Enttec frame."""
        mgr, mock_serial = self._make_manager()
        rdm_packet = bytes([0xCC, 0x01, 0x02])
        expected_frame = build_rdm_send_frame(rdm_packet)

        # Response: a valid Label 11 frame echoing the payload
        response_frame = build_frame(11, bytes([0xAA, 0xBB]))
        mock_serial.read.side_effect = [bytes([b]) for b in response_frame]

        mgr.send_rdm(rdm_packet)

        mock_serial.write.assert_called_once_with(expected_frame)

    def test_returns_parsed_payload(self):
        """send_rdm() returns the payload extracted from the response frame."""
        mgr, mock_serial = self._make_manager()
        payload_bytes = bytes([0x10, 0x20, 0x30])
        response_frame = build_frame(11, payload_bytes)

        mock_serial.read.side_effect = [bytes([b]) for b in response_frame]

        result = mgr.send_rdm(bytes([0xCC]))
        assert result == payload_bytes

    def test_returns_none_on_timeout(self):
        """send_rdm() returns None when no 0xE7 arrives within the timeout."""
        mgr, mock_serial = self._make_manager()

        # Simulate clock advancing past deadline on first read attempt
        with patch("hardware.serial_manager.time.monotonic") as mock_time:
            # First call returns deadline time so loop exits immediately
            mock_time.side_effect = [0.0, 100.0]
            mock_serial.read.return_value = b""

            result = mgr.send_rdm(bytes([0xCC]))

        assert result is None

    def test_returns_none_when_read_returns_empty(self):
        """send_rdm() returns None when read keeps returning empty bytes (true timeout)."""
        mgr, mock_serial = self._make_manager()

        mock_serial.read.return_value = b""
        start = time.monotonic()
        result = mgr.send_rdm(bytes([0xCC]))
        elapsed = time.monotonic() - start

        assert result is None
        # Should have waited approximately 0.2 s (allow generous margin for CI)
        assert elapsed < 2.0

    def test_stops_reading_at_eof_byte(self):
        """Reading stops as soon as 0xE7 is seen; extra bytes are not consumed."""
        mgr, mock_serial = self._make_manager()
        payload = bytes([0x55])
        response_frame = build_frame(11, payload)
        # Feed bytes one at a time, then extra bytes that should NOT be read
        read_sequence = [bytes([b]) for b in response_frame] + [b"\xFF", b"\xFF"]
        mock_serial.read.side_effect = read_sequence

        result = mgr.send_rdm(bytes([0xCC]))
        assert result == payload
        # Calls should stop after the EOF byte of response_frame
        assert mock_serial.read.call_count == len(response_frame)

    def test_acquires_lock(self):
        """send_rdm() must hold the threading.Lock while transacting."""
        mgr, mock_serial = self._make_manager()
        payload = bytes([0xAA])
        response_frame = build_frame(11, payload)
        mock_serial.read.side_effect = [bytes([b]) for b in response_frame]

        lock_held_during_write = []

        original_write = mock_serial.write

        def track_write(data):
            lock_held_during_write.append(mgr._lock.locked())

        mock_serial.write.side_effect = track_write

        mgr.send_rdm(bytes([0xCC]))
        assert all(lock_held_during_write), "Lock must be held during write"

    def test_lock_released_after_call(self):
        """Lock is released after send_rdm() completes."""
        mgr, mock_serial = self._make_manager()
        payload = bytes([0xAA])
        response_frame = build_frame(11, payload)
        mock_serial.read.side_effect = [bytes([b]) for b in response_frame]

        mgr.send_rdm(bytes([0xCC]))
        assert not mgr._lock.locked()


# ---------------------------------------------------------------------------
# send_dmx()
# ---------------------------------------------------------------------------

class TestSendDmx:
    """Tests for SerialManager.send_dmx()."""

    def _make_manager(self) -> tuple[SerialManager, MagicMock]:
        mock_serial = MagicMock()
        mock_serial.is_open = True
        mgr = SerialManager()
        mgr._serial = mock_serial
        return mgr, mock_serial

    def test_writes_correct_frame(self):
        """send_dmx() writes the correct Label 6 Enttec frame."""
        mgr, mock_serial = self._make_manager()
        dmx_data = bytes([0x00] * 512)
        expected_frame = build_dmx_send_frame(dmx_data)

        mgr.send_dmx(dmx_data)

        mock_serial.write.assert_called_once_with(expected_frame)

    def test_does_not_read_response(self):
        """send_dmx() never calls read() — DMX is fire-and-forget."""
        mgr, mock_serial = self._make_manager()
        mgr.send_dmx(bytes([0x80] * 512))
        mock_serial.read.assert_not_called()

    def test_partial_dmx_data(self):
        """send_dmx() works with fewer than 512 channels."""
        mgr, mock_serial = self._make_manager()
        dmx_data = bytes([0xFF, 0x00, 0x80])
        expected_frame = build_dmx_send_frame(dmx_data)

        mgr.send_dmx(dmx_data)

        mock_serial.write.assert_called_once_with(expected_frame)

    def test_acquires_lock(self):
        """send_dmx() holds the threading.Lock while writing."""
        mgr, mock_serial = self._make_manager()
        lock_held = []

        def track_write(data):
            lock_held.append(mgr._lock.locked())

        mock_serial.write.side_effect = track_write
        mgr.send_dmx(bytes([0x00] * 512))
        assert all(lock_held)

    def test_lock_released_after_call(self):
        mgr, mock_serial = self._make_manager()
        mgr.send_dmx(bytes([0x00] * 512))
        assert not mgr._lock.locked()


# ---------------------------------------------------------------------------
# get_firmware_version()
# ---------------------------------------------------------------------------

class TestGetFirmwareVersion:
    """Tests for SerialManager.get_firmware_version()."""

    def _make_manager(self) -> tuple[SerialManager, MagicMock]:
        mock_serial = MagicMock()
        mock_serial.is_open = True
        mgr = SerialManager()
        mgr._serial = mock_serial
        return mgr, mock_serial

    def test_sends_label_14_frame(self):
        """get_firmware_version() must send the Label 14 frame."""
        mgr, mock_serial = self._make_manager()
        expected_frame = build_get_params_frame()

        # Craft a valid Label 14 response: major=1, minor=4, plus extra bytes
        response_payload = bytes([1, 4, 0x00, 0x00, 0x00])
        response_frame = build_frame(14, response_payload)
        mock_serial.read.side_effect = [bytes([b]) for b in response_frame]

        mgr.get_firmware_version()

        mock_serial.write.assert_called_once_with(expected_frame)

    def test_returns_major_minor_tuple(self):
        """Firmware version is returned as (major, minor)."""
        mgr, mock_serial = self._make_manager()
        response_payload = bytes([2, 7, 0x00, 0x00])
        response_frame = build_frame(14, response_payload)
        mock_serial.read.side_effect = [bytes([b]) for b in response_frame]

        result = mgr.get_firmware_version()

        assert result == (2, 7)

    def test_returns_none_on_timeout(self):
        """Returns None when no response arrives within 200ms."""
        mgr, mock_serial = self._make_manager()

        with patch("hardware.serial_manager.time.monotonic") as mock_time:
            mock_time.side_effect = [0.0, 100.0]
            mock_serial.read.return_value = b""

            result = mgr.get_firmware_version()

        assert result is None

    def test_returns_none_when_payload_too_short(self):
        """Returns None if response payload has fewer than 2 bytes."""
        mgr, mock_serial = self._make_manager()
        response_frame = build_frame(14, bytes([1]))  # only 1 byte in payload
        mock_serial.read.side_effect = [bytes([b]) for b in response_frame]

        result = mgr.get_firmware_version()
        assert result is None

    def test_version_zero_zero(self):
        """Handles version 0.0 without error."""
        mgr, mock_serial = self._make_manager()
        response_frame = build_frame(14, bytes([0, 0]))
        mock_serial.read.side_effect = [bytes([b]) for b in response_frame]

        result = mgr.get_firmware_version()
        assert result == (0, 0)

    def test_version_max_values(self):
        """Handles max byte values (255.255)."""
        mgr, mock_serial = self._make_manager()
        response_frame = build_frame(14, bytes([255, 255]))
        mock_serial.read.side_effect = [bytes([b]) for b in response_frame]

        result = mgr.get_firmware_version()
        assert result == (255, 255)

    def test_lock_held_during_transaction(self):
        """Lock is held while the firmware version is being queried."""
        mgr, mock_serial = self._make_manager()
        response_frame = build_frame(14, bytes([1, 0]))
        mock_serial.read.side_effect = [bytes([b]) for b in response_frame]
        lock_held = []

        def track_write(data):
            lock_held.append(mgr._lock.locked())

        mock_serial.write.side_effect = track_write
        mgr.get_firmware_version()
        assert all(lock_held)

    def test_lock_released_after_call(self):
        mgr, mock_serial = self._make_manager()
        response_frame = build_frame(14, bytes([1, 0]))
        mock_serial.read.side_effect = [bytes([b]) for b in response_frame]

        mgr.get_firmware_version()
        assert not mgr._lock.locked()


# ---------------------------------------------------------------------------
# Thread-safety smoke test
# ---------------------------------------------------------------------------

class TestThreadSafety:
    """Smoke test: multiple threads calling send_dmx() must not interleave."""

    def test_concurrent_send_dmx_does_not_raise(self):
        """10 threads sending DMX simultaneously must complete without error."""
        mock_serial = MagicMock()
        mock_serial.is_open = True
        mgr = SerialManager()
        mgr._serial = mock_serial

        errors: list[Exception] = []

        def worker():
            try:
                for _ in range(5):
                    mgr.send_dmx(bytes([0x00] * 512))
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        assert not errors, f"Thread errors: {errors}"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
