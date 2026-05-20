"""
Unit tests for rdm/packet.py
"""

import struct
import unittest

from rdm.constants import (
    CC_GET_COMMAND,
    CC_GET_COMMAND_RESPONSE,
    DEVICE_INFO,
    DMX_START_ADDRESS,
    START_CODE_RDM,
    SUB_START_CODE,
)
from rdm.packet import (
    RDMChecksumError,
    RDMDiscoveryError,
    RDMPacket,
    RDMParseError,
    build_packet,
    checksum,
    decode_disc_response,
    generate_controller_uid,
    parse_packet,
)

# Fixture UIDs used across tests
DEST_UID = bytes([0x01, 0x02, 0x03, 0x04, 0x05, 0x06])
SRC_UID  = bytes([0x7F, 0xF0, 0xAA, 0xBB, 0xCC, 0xDD])


# ---------------------------------------------------------------------------
# checksum()
# ---------------------------------------------------------------------------

class TestChecksum(unittest.TestCase):

    def test_empty(self):
        self.assertEqual(checksum(b''), 0)

    def test_single_byte(self):
        self.assertEqual(checksum(b'\xAB'), 0xAB)

    def test_sum(self):
        self.assertEqual(checksum(b'\x01\x02\x03'), 6)

    def test_wraps_to_uint16(self):
        # 256 * 0xFF = 65280 + 255 would overflow uint16 without masking
        data = bytes([0xFF] * 256)
        expected = (0xFF * 256) & 0xFFFF
        self.assertEqual(checksum(data), expected)

    def test_known_value(self):
        # Sum of 0xCC + 0x01 + 0x1A = 0xE7 (simple known short header)
        self.assertEqual(checksum(bytes([0xCC, 0x01, 0x1A])), 0xE7)


# ---------------------------------------------------------------------------
# build_packet() — byte layout
# ---------------------------------------------------------------------------

class TestBuildPacket(unittest.TestCase):

    def _build(self, pd=b'', port_id=1, sub_device=0, tn=0x42, cc=CC_GET_COMMAND, pid=DEVICE_INFO):
        return build_packet(DEST_UID, SRC_UID, tn, cc, pid, pd, port_id, sub_device)

    def test_minimum_length(self):
        pkt = self._build()
        # min length = 24 (header) + 0 (PDL) + 2 (checksum) = 26
        self.assertEqual(len(pkt), 26)

    def test_start_codes(self):
        pkt = self._build()
        self.assertEqual(pkt[0], START_CODE_RDM)   # 0xCC
        self.assertEqual(pkt[1], SUB_START_CODE)   # 0x01

    def test_message_length_field_no_pd(self):
        pkt = self._build()
        self.assertEqual(pkt[2], 26)  # 24 + 0 + 2

    def test_message_length_field_with_pd(self):
        pkt = self._build(pd=b'\x00\x01\x02')  # 3 bytes PD
        self.assertEqual(pkt[2], 29)            # 24 + 3 + 2

    def test_dest_uid_placement(self):
        pkt = self._build()
        self.assertEqual(pkt[3:9], DEST_UID)

    def test_src_uid_placement(self):
        pkt = self._build()
        self.assertEqual(pkt[9:15], SRC_UID)

    def test_transaction_number(self):
        pkt = self._build(tn=0xBE)
        self.assertEqual(pkt[15], 0xBE)

    def test_port_id(self):
        pkt = self._build(port_id=3)
        self.assertEqual(pkt[16], 3)

    def test_message_count_always_zero(self):
        pkt = self._build()
        self.assertEqual(pkt[17], 0)

    def test_sub_device_big_endian(self):
        pkt = self._build(sub_device=0x0102)
        sub_dev = struct.unpack_from('>H', pkt, 18)[0]
        self.assertEqual(sub_dev, 0x0102)

    def test_command_class(self):
        pkt = self._build(cc=CC_GET_COMMAND)
        self.assertEqual(pkt[20], CC_GET_COMMAND)

    def test_pid_big_endian(self):
        pkt = self._build(pid=DEVICE_INFO)
        pid_val = struct.unpack_from('>H', pkt, 21)[0]
        self.assertEqual(pid_val, DEVICE_INFO)

    def test_pdl_field(self):
        pd = b'\xDE\xAD\xBE\xEF'
        pkt = self._build(pd=pd)
        self.assertEqual(pkt[23], 4)

    def test_pd_bytes(self):
        pd = b'\xDE\xAD\xBE\xEF'
        pkt = self._build(pd=pd)
        self.assertEqual(pkt[24:28], pd)

    def test_checksum_appended_correctly(self):
        pkt = self._build()
        body = pkt[:-2]
        expected_csum = checksum(body)
        actual_csum = struct.unpack_from('>H', pkt, len(pkt) - 2)[0]
        self.assertEqual(actual_csum, expected_csum)

    def test_checksum_with_pd(self):
        pd = bytes(range(10))
        pkt = build_packet(DEST_UID, SRC_UID, 0, CC_GET_COMMAND, DEVICE_INFO, pd)
        body = pkt[:-2]
        expected_csum = checksum(body)
        actual_csum = struct.unpack_from('>H', pkt, len(pkt) - 2)[0]
        self.assertEqual(actual_csum, expected_csum)

    def test_rejects_bad_dest_uid_length(self):
        with self.assertRaises(RDMParseError):
            build_packet(b'\x01\x02', SRC_UID, 0, CC_GET_COMMAND, DEVICE_INFO)

    def test_rejects_bad_src_uid_length(self):
        with self.assertRaises(RDMParseError):
            build_packet(DEST_UID, b'\x01\x02', 0, CC_GET_COMMAND, DEVICE_INFO)

    def test_rejects_pd_too_long(self):
        with self.assertRaises(RDMParseError):
            build_packet(DEST_UID, SRC_UID, 0, CC_GET_COMMAND, DEVICE_INFO, pd=bytes(232))

    def test_max_pd_accepted(self):
        pkt = build_packet(DEST_UID, SRC_UID, 0, CC_GET_COMMAND, DEVICE_INFO, pd=bytes(231))
        self.assertEqual(len(pkt), 26 + 231)

    def test_tn_wraps_at_256(self):
        # tn is stored as a single byte — 256 should wrap to 0
        pkt = self._build(tn=256)
        self.assertEqual(pkt[15], 0)


# ---------------------------------------------------------------------------
# parse_packet() — round-trip and validation
# ---------------------------------------------------------------------------

class TestParsePacket(unittest.TestCase):

    def _roundtrip(self, pd=b'', port_id=1, sub_device=0, tn=0x10,
                   cc=CC_GET_COMMAND_RESPONSE, pid=DEVICE_INFO):
        raw = build_packet(DEST_UID, SRC_UID, tn, cc, pid, pd, port_id, sub_device)
        return parse_packet(raw)

    def test_round_trip_no_pd(self):
        pkt = self._roundtrip()
        self.assertEqual(pkt.dest_uid, DEST_UID)
        self.assertEqual(pkt.src_uid, SRC_UID)
        self.assertEqual(pkt.tn, 0x10)
        self.assertEqual(pkt.cc, CC_GET_COMMAND_RESPONSE)
        self.assertEqual(pkt.pid, DEVICE_INFO)
        self.assertEqual(pkt.pdl, 0)
        self.assertEqual(pkt.pd, b'')

    def test_round_trip_with_pd(self):
        pd = bytes([0x00, 0x01, 0x00, 0x28, 0x00, 0x01])  # example DEVICE_INFO response excerpt
        pkt = self._roundtrip(pd=pd, cc=CC_GET_COMMAND_RESPONSE, pid=DEVICE_INFO)
        self.assertEqual(pkt.pd, pd)
        self.assertEqual(pkt.pdl, 6)

    def test_response_type_field(self):
        pkt = self._roundtrip(port_id=0x02)
        self.assertEqual(pkt.response_type, 0x02)

    def test_sub_device(self):
        pkt = self._roundtrip(sub_device=0x0003)
        self.assertEqual(pkt.sub_device, 0x0003)

    def test_message_count_is_zero(self):
        pkt = self._roundtrip()
        self.assertEqual(pkt.message_count, 0)

    def test_returns_rdmpacket_instance(self):
        pkt = self._roundtrip()
        self.assertIsInstance(pkt, RDMPacket)

    # --- Error cases ---

    def test_raises_on_too_short(self):
        with self.assertRaises(RDMParseError):
            parse_packet(b'\xCC\x01' + bytes(10))

    def test_raises_on_wrong_start_code(self):
        raw = build_packet(DEST_UID, SRC_UID, 0, CC_GET_COMMAND, DEVICE_INFO)
        raw = b'\xEE' + raw[1:]
        with self.assertRaises(RDMParseError):
            parse_packet(raw)

    def test_raises_on_wrong_sub_start_code(self):
        raw = build_packet(DEST_UID, SRC_UID, 0, CC_GET_COMMAND, DEVICE_INFO)
        raw = raw[0:1] + b'\x02' + raw[2:]
        with self.assertRaises(RDMParseError):
            parse_packet(raw)

    def test_raises_on_bad_checksum(self):
        raw = bytearray(build_packet(DEST_UID, SRC_UID, 0, CC_GET_COMMAND, DEVICE_INFO))
        raw[-1] ^= 0xFF  # corrupt last byte of checksum
        with self.assertRaises(RDMChecksumError):
            parse_packet(bytes(raw))

    def test_raises_on_buffer_shorter_than_msg_len(self):
        raw = build_packet(DEST_UID, SRC_UID, 0, CC_GET_COMMAND, DEVICE_INFO)
        # Truncate to fewer bytes than msg_len declares
        with self.assertRaises(RDMParseError):
            parse_packet(raw[:20])

    def test_checksum_error_not_parse_error(self):
        """Bad checksum must raise RDMChecksumError specifically, not RDMParseError."""
        raw = bytearray(build_packet(DEST_UID, SRC_UID, 0, CC_GET_COMMAND, DEVICE_INFO))
        raw[-2] ^= 0xFF
        with self.assertRaises(RDMChecksumError):
            parse_packet(bytes(raw))
        # Confirm it is NOT RDMParseError
        try:
            parse_packet(bytes(raw))
        except RDMChecksumError:
            pass
        except RDMParseError:
            self.fail("RDMParseError raised instead of RDMChecksumError")


# ---------------------------------------------------------------------------
# decode_disc_response()
# ---------------------------------------------------------------------------

def _encode_disc_uid(uid: bytes) -> bytes:
    """
    Helper: encode a 6-byte UID the way a real RDM device would transmit it
    in a DISC_UNIQUE_BRANCH response (after the 0xAA separator).
    """
    encoded = bytearray()
    for b in uid:
        encoded.append(b | 0xAA)
        encoded.append(b | 0x55)
    # Append encoded checksum
    csum = (sum(uid)) & 0xFFFF
    csum_hi = (csum >> 8) & 0xFF
    csum_lo = csum & 0xFF
    encoded.append(csum_hi | 0xAA)
    encoded.append(csum_hi | 0x55)
    encoded.append(csum_lo | 0xAA)
    encoded.append(csum_lo | 0x55)
    return bytes(encoded)


class TestDecodeDiscResponse(unittest.TestCase):

    def test_no_preamble(self):
        uid = bytes([0x01, 0x02, 0x03, 0x04, 0x05, 0x06])
        raw = b'\xAA' + _encode_disc_uid(uid)
        self.assertEqual(decode_disc_response(raw), uid)

    def test_max_preamble(self):
        uid = bytes([0x7F, 0xF0, 0xAA, 0xBB, 0xCC, 0xDD])
        raw = b'\xFE' * 7 + b'\xAA' + _encode_disc_uid(uid)
        self.assertEqual(decode_disc_response(raw), uid)

    def test_partial_preamble(self):
        uid = bytes([0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC])
        raw = b'\xFE' * 3 + b'\xAA' + _encode_disc_uid(uid)
        self.assertEqual(decode_disc_response(raw), uid)

    def test_returns_6_bytes(self):
        uid = bytes([0x00, 0x01, 0x02, 0x03, 0x04, 0x05])
        raw = b'\xAA' + _encode_disc_uid(uid)
        result = decode_disc_response(raw)
        self.assertEqual(len(result), 6)

    def test_raises_if_no_separator(self):
        with self.assertRaises(RDMDiscoveryError):
            decode_disc_response(b'\xFE' * 7 + bytes(16))  # no 0xAA

    def test_raises_on_bad_preamble_byte(self):
        uid = bytes([0x01, 0x02, 0x03, 0x04, 0x05, 0x06])
        # Insert a non-0xFE byte before the separator
        raw = b'\xFE\xDE\xAA' + _encode_disc_uid(uid)
        with self.assertRaises(RDMDiscoveryError):
            decode_disc_response(raw)

    def test_raises_on_preamble_too_long(self):
        uid = bytes([0x01, 0x02, 0x03, 0x04, 0x05, 0x06])
        raw = b'\xFE' * 8 + b'\xAA' + _encode_disc_uid(uid)
        with self.assertRaises(RDMDiscoveryError):
            decode_disc_response(raw)

    def test_raises_on_encoded_block_too_short(self):
        with self.assertRaises(RDMDiscoveryError):
            decode_disc_response(b'\xAA' + bytes(10))  # only 10 bytes, need 16

    def test_raises_on_bad_checksum(self):
        uid = bytes([0x01, 0x02, 0x03, 0x04, 0x05, 0x06])
        raw = bytearray(b'\xAA' + _encode_disc_uid(uid))
        raw[-1] ^= 0xFF  # corrupt checksum encoding
        with self.assertRaises(RDMDiscoveryError):
            decode_disc_response(bytes(raw))

    def test_uid_with_all_zeros(self):
        uid = bytes(6)
        raw = b'\xAA' + _encode_disc_uid(uid)
        self.assertEqual(decode_disc_response(raw), uid)

    def test_uid_with_all_0xff(self):
        uid = bytes([0xFF] * 6)
        raw = b'\xAA' + _encode_disc_uid(uid)
        self.assertEqual(decode_disc_response(raw), uid)


# ---------------------------------------------------------------------------
# generate_controller_uid()
# ---------------------------------------------------------------------------

class TestGenerateControllerUid(unittest.TestCase):

    def test_returns_6_bytes(self):
        uid = generate_controller_uid()
        self.assertEqual(len(uid), 6)

    def test_manufacturer_prefix(self):
        uid = generate_controller_uid()
        self.assertEqual(uid[:2], b'\x7f\xf0')

    def test_different_on_each_call(self):
        # Probabilistically: P(collision) = 1/2^32 ≈ 2.3e-10
        uid1 = generate_controller_uid()
        uid2 = generate_controller_uid()
        self.assertNotEqual(uid1, uid2)

    def test_returns_bytes_type(self):
        uid = generate_controller_uid()
        self.assertIsInstance(uid, bytes)


if __name__ == '__main__':
    unittest.main(verbosity=2)
