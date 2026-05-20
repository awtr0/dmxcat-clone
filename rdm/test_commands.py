"""
Unit tests for rdm/commands.py

Uses unittest.mock.Mock to stub out SerialManager.send_rdm(). All responses
are built with rdm.packet.build_packet so checksums are valid.
"""

import struct
import unittest
from unittest.mock import MagicMock

from rdm.constants import (
    CC_GET_COMMAND_RESPONSE,
    CC_SET_COMMAND_RESPONSE,
    RT_ACK,
    RT_NACK_REASON,
)
from rdm.packet import build_packet

from rdm.commands import (
    DeviceInfo,
    get_device_info,
    get_device_label,
    get_manufacturer_label,
    get_personality_description,
    mute_device,
    set_dmx_personality,
    set_dmx_start_address,
    unmute_all,
)

# ---------------------------------------------------------------------------
# Fixed UIDs used throughout
# ---------------------------------------------------------------------------

CONTROLLER_UID = b'\x00\x01\x00\x00\x00\x01'
DEVICE_UID     = b'\x00\x01\xAA\xBB\xCC\xDD'


# ---------------------------------------------------------------------------
# Helper: build a minimal valid RDM response packet
# ---------------------------------------------------------------------------

def _make_response(cc, pid, response_type, pd=b''):
    """Build a raw RDM response packet with the given fields."""
    return build_packet(
        dest_uid=CONTROLLER_UID,
        src_uid=DEVICE_UID,
        tn=1,
        cc=cc,
        pid=pid,
        pd=pd,
        port_id=response_type,   # port_id doubles as response_type byte in responses
    )


def _make_get_response(pid, response_type, pd=b''):
    return _make_response(CC_GET_COMMAND_RESPONSE, pid, response_type, pd)


def _make_set_response(pid, response_type, pd=b''):
    return _make_response(CC_SET_COMMAND_RESPONSE, pid, response_type, pd)


def _mock_serial(return_value):
    """Return a Mock whose send_rdm() returns *return_value*."""
    s = MagicMock()
    s.send_rdm.return_value = return_value
    return s


# ---------------------------------------------------------------------------
# DeviceInfo tests
# ---------------------------------------------------------------------------

class TestGetDeviceInfo(unittest.TestCase):

    def _build_device_info_pd(
        self,
        footprint=4,
        personality=2,
        personality_count=3,
        start_address=100,
    ):
        """Build a 19-byte DEVICE_INFO PD."""
        pd = bytearray(19)
        # bytes 0-1: RDM Protocol Version (irrelevant)
        struct.pack_into('>H', pd, 0, 0x0100)
        # bytes 2-3: Device Model ID
        struct.pack_into('>H', pd, 2, 0x1234)
        # bytes 4-5: Product Category
        struct.pack_into('>H', pd, 4, 0x0100)
        # bytes 6-9: Software Version ID
        struct.pack_into('>I', pd, 6, 0xDEADBEEF)
        # bytes 10-11: DMX Footprint
        struct.pack_into('>H', pd, 10, footprint)
        # byte 12: Current Personality
        pd[12] = personality
        # byte 13: Personality Count
        pd[13] = personality_count
        # bytes 14-15: DMX Start Address
        struct.pack_into('>H', pd, 14, start_address)
        # bytes 16-17: Sub-Device Count
        struct.pack_into('>H', pd, 16, 0)
        # byte 18: Sensor Count
        pd[18] = 0
        return bytes(pd)

    def test_parses_correctly(self):
        pd = self._build_device_info_pd(
            footprint=8, personality=1, personality_count=4, start_address=200
        )
        raw = _make_get_response(0x0060, RT_ACK, pd)
        serial = _mock_serial(raw)

        result = get_device_info(serial, DEVICE_UID, CONTROLLER_UID, tn=1)

        self.assertIsInstance(result, DeviceInfo)
        self.assertEqual(result.dmx_footprint, 8)
        self.assertEqual(result.current_personality, 1)
        self.assertEqual(result.personality_count, 4)
        self.assertEqual(result.dmx_start_address, 200)

    def test_parses_boundary_start_address(self):
        pd = self._build_device_info_pd(start_address=512, footprint=16,
                                         personality=3, personality_count=5)
        raw = _make_get_response(0x0060, RT_ACK, pd)
        result = get_device_info(_mock_serial(raw), DEVICE_UID, CONTROLLER_UID, tn=2)
        self.assertEqual(result.dmx_start_address, 512)

    def test_returns_none_on_timeout(self):
        result = get_device_info(_mock_serial(None), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertIsNone(result)

    def test_returns_none_on_nack(self):
        raw = _make_get_response(0x0060, RT_NACK_REASON, struct.pack('>H', 0x0000))
        result = get_device_info(_mock_serial(raw), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertIsNone(result)

    def test_returns_none_on_short_pd(self):
        # Only 10 bytes — too short to parse footprint (needs at least 19)
        raw = _make_get_response(0x0060, RT_ACK, b'\x00' * 10)
        result = get_device_info(_mock_serial(raw), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertIsNone(result)

    def test_returns_none_on_garbled_packet(self):
        result = get_device_info(_mock_serial(b'\xFF\xFF\xFF'), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertIsNone(result)


# ---------------------------------------------------------------------------
# DeviceLabel tests
# ---------------------------------------------------------------------------

class TestGetDeviceLabel(unittest.TestCase):

    def test_returns_decoded_string(self):
        label = "Stage Light 1"
        raw = _make_get_response(0x0082, RT_ACK, label.encode('utf-8'))
        result = get_device_label(_mock_serial(raw), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertEqual(result, label)

    def test_returns_empty_string_for_empty_pd(self):
        raw = _make_get_response(0x0082, RT_ACK, b'')
        result = get_device_label(_mock_serial(raw), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertEqual(result, '')

    def test_returns_none_on_timeout(self):
        result = get_device_label(_mock_serial(None), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertIsNone(result)

    def test_returns_none_on_nack(self):
        raw = _make_get_response(0x0082, RT_NACK_REASON, struct.pack('>H', 0x0000))
        result = get_device_label(_mock_serial(raw), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertIsNone(result)

    def test_returns_none_on_garbled_packet(self):
        result = get_device_label(_mock_serial(b'\xDE\xAD'), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertIsNone(result)


# ---------------------------------------------------------------------------
# ManufacturerLabel tests
# ---------------------------------------------------------------------------

class TestGetManufacturerLabel(unittest.TestCase):

    def test_returns_decoded_string(self):
        label = "ACME Lighting Co"
        raw = _make_get_response(0x0081, RT_ACK, label.encode('utf-8'))
        result = get_manufacturer_label(_mock_serial(raw), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertEqual(result, label)

    def test_returns_none_on_timeout(self):
        result = get_manufacturer_label(_mock_serial(None), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertIsNone(result)

    def test_returns_none_on_nack(self):
        raw = _make_get_response(0x0081, RT_NACK_REASON, struct.pack('>H', 0x0000))
        result = get_manufacturer_label(_mock_serial(raw), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertIsNone(result)


# ---------------------------------------------------------------------------
# PersonalityDescription tests
# ---------------------------------------------------------------------------

class TestGetPersonalityDescription(unittest.TestCase):

    def _make_personality_pd(self, idx, slot_count, description):
        desc_bytes = description.encode('ascii')[:33]
        return bytes([idx, slot_count]) + desc_bytes

    def test_parses_description(self):
        pd = self._make_personality_pd(1, 8, "Standard Mode")
        raw = _make_get_response(0x00E2, RT_ACK, pd)
        result = get_personality_description(
            _mock_serial(raw), DEVICE_UID, 1, CONTROLLER_UID, tn=1
        )
        self.assertEqual(result, "Standard Mode")

    def test_parses_description_strips_null_padding(self):
        # Pad with null bytes as some devices do
        pd = self._make_personality_pd(2, 4, "Extended\x00\x00\x00")
        raw = _make_get_response(0x00E2, RT_ACK, pd)
        result = get_personality_description(
            _mock_serial(raw), DEVICE_UID, 2, CONTROLLER_UID, tn=1
        )
        self.assertEqual(result, "Extended")

    def test_returns_none_on_timeout(self):
        result = get_personality_description(
            _mock_serial(None), DEVICE_UID, 1, CONTROLLER_UID, tn=1
        )
        self.assertIsNone(result)

    def test_returns_none_on_nack(self):
        raw = _make_get_response(0x00E2, RT_NACK_REASON, struct.pack('>H', 0x0006))
        result = get_personality_description(
            _mock_serial(raw), DEVICE_UID, 1, CONTROLLER_UID, tn=1
        )
        self.assertIsNone(result)

    def test_returns_none_on_short_pd(self):
        # Only 2 bytes — no description bytes (need at least 3)
        raw = _make_get_response(0x00E2, RT_ACK, bytes([1, 8]))
        result = get_personality_description(
            _mock_serial(raw), DEVICE_UID, 1, CONTROLLER_UID, tn=1
        )
        self.assertIsNone(result)

    def test_returns_empty_string_for_empty_description(self):
        # 3 bytes: idx + slot_count + one null — description is empty after strip
        pd = bytes([1, 4, 0x00])
        raw = _make_get_response(0x00E2, RT_ACK, pd)
        result = get_personality_description(
            _mock_serial(raw), DEVICE_UID, 1, CONTROLLER_UID, tn=1
        )
        self.assertEqual(result, '')


# ---------------------------------------------------------------------------
# SetDmxStartAddress tests
# ---------------------------------------------------------------------------

class TestSetDmxStartAddress(unittest.TestCase):

    def test_returns_true_on_ack(self):
        raw = _make_set_response(0x00F0, RT_ACK)
        result = set_dmx_start_address(
            _mock_serial(raw), DEVICE_UID, 100, CONTROLLER_UID, tn=1
        )
        self.assertTrue(result)

    def test_returns_false_on_nack(self):
        raw = _make_set_response(0x00F0, RT_NACK_REASON, struct.pack('>H', 0x0006))
        result = set_dmx_start_address(
            _mock_serial(raw), DEVICE_UID, 513, CONTROLLER_UID, tn=1
        )
        self.assertFalse(result)

    def test_returns_false_on_timeout(self):
        result = set_dmx_start_address(
            _mock_serial(None), DEVICE_UID, 1, CONTROLLER_UID, tn=1
        )
        self.assertFalse(result)

    def test_returns_false_on_garbled_response(self):
        result = set_dmx_start_address(
            _mock_serial(b'\x00\x01'), DEVICE_UID, 1, CONTROLLER_UID, tn=1
        )
        self.assertFalse(result)

    def test_sends_correct_pd(self):
        """Verify the outgoing packet carries the address as 2-byte BE uint16."""
        raw = _make_set_response(0x00F0, RT_ACK)
        serial = _mock_serial(raw)

        set_dmx_start_address(serial, DEVICE_UID, 256, CONTROLLER_UID, tn=5)

        sent_packet = serial.send_rdm.call_args[0][0]
        # PDL is byte 23 of the RDM packet; PD starts at byte 24
        pdl = sent_packet[23]
        self.assertEqual(pdl, 2)
        self.assertEqual(sent_packet[24:26], b'\x01\x00')  # 256 in big-endian


# ---------------------------------------------------------------------------
# SetDmxPersonality tests
# ---------------------------------------------------------------------------

class TestSetDmxPersonality(unittest.TestCase):

    def test_returns_true_on_ack(self):
        raw = _make_set_response(0x00E1, RT_ACK)
        result = set_dmx_personality(
            _mock_serial(raw), DEVICE_UID, 2, CONTROLLER_UID, tn=1
        )
        self.assertTrue(result)

    def test_returns_false_on_nack(self):
        raw = _make_set_response(0x00E1, RT_NACK_REASON, struct.pack('>H', 0x0006))
        result = set_dmx_personality(
            _mock_serial(raw), DEVICE_UID, 99, CONTROLLER_UID, tn=1
        )
        self.assertFalse(result)

    def test_returns_false_on_timeout(self):
        result = set_dmx_personality(
            _mock_serial(None), DEVICE_UID, 1, CONTROLLER_UID, tn=1
        )
        self.assertFalse(result)

    def test_sends_correct_pd(self):
        """Verify the outgoing packet carries the personality as a single byte."""
        raw = _make_set_response(0x00E1, RT_ACK)
        serial = _mock_serial(raw)

        set_dmx_personality(serial, DEVICE_UID, 3, CONTROLLER_UID, tn=7)

        sent_packet = serial.send_rdm.call_args[0][0]
        pdl = sent_packet[23]
        self.assertEqual(pdl, 1)
        self.assertEqual(sent_packet[24], 3)


# ---------------------------------------------------------------------------
# MuteDevice / UnmuteAll tests
# ---------------------------------------------------------------------------

class TestMuteUnmute(unittest.TestCase):

    def test_mute_returns_true_when_response_received(self):
        # Any non-None bytes counts as a response
        raw = b'\xCC\x01\x1A' + CONTROLLER_UID + DEVICE_UID + b'\x01\x00\x00\x00\x00\x11\x00\x02\x00\x01\x9E'
        result = mute_device(_mock_serial(raw), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertTrue(result)

    def test_mute_returns_false_on_timeout(self):
        result = mute_device(_mock_serial(None), DEVICE_UID, CONTROLLER_UID, tn=1)
        self.assertFalse(result)

    def test_unmute_all_always_returns_true(self):
        # Even when timeout occurs, unmute_all is fire-and-forget
        result = unmute_all(_mock_serial(None), CONTROLLER_UID, tn=1)
        self.assertTrue(result)

    def test_unmute_all_sends_to_broadcast_uid(self):
        serial = _mock_serial(None)
        unmute_all(serial, CONTROLLER_UID, tn=2)
        sent_packet = serial.send_rdm.call_args[0][0]
        # Destination UID is bytes 3-8
        self.assertEqual(sent_packet[3:9], b'\xFF\xFF\xFF\xFF\xFF\xFF')


if __name__ == '__main__':
    unittest.main()
