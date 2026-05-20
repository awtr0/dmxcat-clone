"""
Unit tests for rdm/discovery.py

Tests cover:
- Empty line (all send_rdm calls return None) → returns []
- Single device found → mute called, device in result, progress_callback fired
- Collision then clean decode → bisection and recursion
- progress_callback receives correct incremental count
- Transaction number (tn) increments for every packet sent
"""

import struct
import unittest
from unittest.mock import Mock, call, patch

from rdm.constants import (
    BROADCAST_UID,
    CC_DISC_COMMAND,
    DISC_MUTE,
    DISC_UNIQUE_BRANCH,
    DISC_UN_MUTE,
)
from rdm.packet import build_packet, checksum
from rdm.discovery import discover_all_devices, _tree_walk


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

SRC_UID = bytes.fromhex("001122334455")


def _make_disc_response(uid: bytes) -> bytes:
    """Build a valid DISC_UNIQUE_BRANCH response frame for *uid*."""
    def _encode_byte(b: int):
        return bytes([b | 0xAA, b | 0x55])

    encoded_uid = b''.join(_encode_byte(b) for b in uid)
    csum = checksum(uid)
    csum_hi, csum_lo = (csum >> 8) & 0xFF, csum & 0xFF
    encoded_csum = _encode_byte(csum_hi) + _encode_byte(csum_lo)

    preamble = b'\xFE\xFE\xFE\xFE\xFE\xFE\xFE'  # 7 bytes (max)
    separator = b'\xAA'
    return preamble + separator + encoded_uid + encoded_csum


def _garbled_response() -> bytes:
    """
    Return bytes that always cause decode_disc_response to raise RDMDiscoveryError.

    A real collision on the bus produces a garbled waveform; the simplest way to
    model this reliably is to inject a non-0xFE byte before the 0xAA separator,
    which makes decode_disc_response complain about an unexpected preamble byte.
    Simple bit-flipping does not work reliably because the pairwise-AND decoding
    can mask certain flipped bits, yielding a valid checksum by coincidence.
    """
    # 3 valid preamble bytes, then a rogue 0x00 — no valid 0xAA separator follows
    return b'\xFE\xFE\xFE\x00' + b'\x00' * 20


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestDiscoverEmptyLine(unittest.TestCase):
    """When every send_rdm returns None there are no devices on the line."""

    def test_returns_empty_list(self):
        sm = Mock()
        sm.send_rdm.return_value = None

        result = discover_all_devices(sm, SRC_UID)

        self.assertEqual(result, [])

    def test_sends_unmute_broadcast_first(self):
        """First call must be a DISC_UN_MUTE to BROADCAST_UID."""
        sm = Mock()
        sm.send_rdm.return_value = None

        discover_all_devices(sm, SRC_UID)

        first_call_packet = sm.send_rdm.call_args_list[0][0][0]
        # Destination UID lives at bytes 3-8
        dest_uid = first_call_packet[3:9]
        self.assertEqual(dest_uid, BROADCAST_UID)
        # Command class at byte 20
        self.assertEqual(first_call_packet[20], CC_DISC_COMMAND)
        # PID at bytes 21-22
        pid = struct.unpack_from('>H', first_call_packet, 21)[0]
        self.assertEqual(pid, DISC_UN_MUTE)


class TestDiscoverSingleDevice(unittest.TestCase):
    """One device on the line: clean decode, mute, append, callback."""

    UID_A = bytes.fromhex("AABBCCDDEEFF")

    def _make_sm(self):
        """
        serial_manager that:
          call 0 (unmute)          → None
          call 1 (disc full range) → valid DISC response for UID_A
          call 2 (mute UID_A)      → None  (ignored)
          call 3 (recheck range)   → None  (no more devices)
        """
        sm = Mock()
        responses = [
            None,                                   # unmute broadcast
            _make_disc_response(self.UID_A),        # first DISC_UNIQUE_BRANCH
            None,                                   # mute
            None,                                   # recheck
        ]
        sm.send_rdm.side_effect = responses
        return sm

    def test_device_in_result(self):
        sm = self._make_sm()
        result = discover_all_devices(sm, SRC_UID)
        self.assertEqual(result, [self.UID_A])

    def test_mute_called_with_correct_uid(self):
        sm = self._make_sm()
        discover_all_devices(sm, SRC_UID)

        # Third call (index 2) should be the MUTE packet directed at UID_A
        mute_packet = sm.send_rdm.call_args_list[2][0][0]
        dest_uid = mute_packet[3:9]
        self.assertEqual(dest_uid, self.UID_A)
        pid = struct.unpack_from('>H', mute_packet, 21)[0]
        self.assertEqual(pid, DISC_MUTE)

    def test_progress_callback_called_once(self):
        sm = self._make_sm()
        cb = Mock()
        discover_all_devices(sm, SRC_UID, progress_callback=cb)
        cb.assert_called_once_with(1)

    def test_no_progress_callback_no_error(self):
        sm = self._make_sm()
        # Should not raise even without a callback
        discover_all_devices(sm, SRC_UID, progress_callback=None)


class TestDiscoverTwoDevicesNoCollision(unittest.TestCase):
    """
    Two devices respond in separate sub-ranges — no collision ever occurs.
    The recheck after finding UID_A returns UID_B, triggering bisection.
    The mock tracks mute state so already-muted devices stay silent.
    """

    UID_A = bytes.fromhex("000000000001")  # in lower half (≤ mid)
    UID_B = bytes.fromhex("800000000001")  # in upper half (> mid)
    MID = 0x7FFFFFFFFFFF

    def test_both_devices_found(self):
        uid_a_resp = _make_disc_response(self.UID_A)
        uid_b_resp = _make_disc_response(self.UID_B)

        sm = Mock()
        muted = set()
        # track DISC_UNIQUE_BRANCH call index separately
        disc_call_idx = [0]

        def smart_send(packet):
            pid = struct.unpack_from('>H', packet, 21)[0]

            if pid == DISC_UN_MUTE:
                muted.clear()
                return None

            if pid == DISC_MUTE:
                dest = packet[3:9]
                muted.add(bytes(dest))
                return None

            if pid == DISC_UNIQUE_BRANCH:
                lower = int.from_bytes(packet[24:30], 'big')
                upper = int.from_bytes(packet[30:36], 'big')
                idx = disc_call_idx[0]
                disc_call_idx[0] += 1

                # First full-range probe → UID_A
                if lower == 0 and upper == 0xFFFFFFFFFFFF and idx == 0:
                    return uid_a_resp
                # Recheck full-range (after UID_A muted) → UID_B triggers bisect
                if lower == 0 and upper == 0xFFFFFFFFFFFF and idx == 1:
                    return uid_b_resp

                # Lower-half probes: UID_A is muted → silence
                if upper <= self.MID:
                    return None
                # Upper-half probes: UID_B if not yet muted
                if lower > self.MID:
                    if bytes(self.UID_B) not in muted:
                        return uid_b_resp
                    return None
                return None
            return None

        sm.send_rdm.side_effect = smart_send

        result = discover_all_devices(sm, SRC_UID)
        self.assertIn(self.UID_A, result)
        self.assertIn(self.UID_B, result)


class TestCollisionBisection(unittest.TestCase):
    """
    Simulate a collision on the first probe: two devices respond simultaneously.
    The algorithm should bisect and find each device in its own sub-range.
    The mock tracks mute state so found devices stop responding once muted.
    """

    UID_LO = bytes.fromhex("000000000010")  # falls in lower half (≤ MID)
    UID_HI = bytes.fromhex("800000000010")  # falls in upper half (> MID)
    MID = 0x7FFFFFFFFFFF

    def test_both_found_after_collision(self):
        lo_resp = _make_disc_response(self.UID_LO)
        hi_resp = _make_disc_response(self.UID_HI)
        garbled = _garbled_response()

        sm = Mock()
        muted = set()

        def smart_send(packet):
            pid = struct.unpack_from('>H', packet, 21)[0]

            if pid == DISC_UN_MUTE:
                muted.clear()
                return None

            if pid == DISC_MUTE:
                muted.add(bytes(packet[3:9]))
                return None

            if pid == DISC_UNIQUE_BRANCH:
                lower = int.from_bytes(packet[24:30], 'big')
                upper = int.from_bytes(packet[30:36], 'big')

                if lower == 0 and upper == 0xFFFFFFFFFFFF:
                    return garbled           # initial collision on full range

                # Lower half: return lo_resp only if not yet muted
                if upper <= self.MID:
                    return None if bytes(self.UID_LO) in muted else lo_resp

                # Upper half: return hi_resp only if not yet muted
                if lower > self.MID:
                    return None if bytes(self.UID_HI) in muted else hi_resp

            return None

        sm.send_rdm.side_effect = smart_send

        result = discover_all_devices(sm, SRC_UID)
        self.assertIn(self.UID_LO, result)
        self.assertIn(self.UID_HI, result)
        self.assertEqual(len(result), 2)


class TestProgressCallback(unittest.TestCase):
    """progress_callback(n) is called once per found device; values are 1, 2, 3, …"""

    # Use UIDs that fall cleanly in lower / upper halves of the 48-bit space
    UID_A = bytes.fromhex("000000000001")  # lower half
    UID_B = bytes.fromhex("800000000001")  # upper half
    MID = 0x7FFFFFFFFFFF

    def test_callback_counts_are_sequential(self):
        uid_a_resp = _make_disc_response(self.UID_A)
        uid_b_resp = _make_disc_response(self.UID_B)

        sm = Mock()
        muted = set()
        disc_call_idx = [0]

        def smart_send(packet):
            pid = struct.unpack_from('>H', packet, 21)[0]
            if pid == DISC_UN_MUTE:
                muted.clear()
                return None
            if pid == DISC_MUTE:
                muted.add(bytes(packet[3:9]))
                return None
            if pid == DISC_UNIQUE_BRANCH:
                lower = int.from_bytes(packet[24:30], 'big')
                upper = int.from_bytes(packet[30:36], 'big')
                idx = disc_call_idx[0]
                disc_call_idx[0] += 1

                if lower == 0 and upper == 0xFFFFFFFFFFFF and idx == 0:
                    return uid_a_resp
                if lower == 0 and upper == 0xFFFFFFFFFFFF and idx == 1:
                    return uid_b_resp
                if upper <= self.MID:
                    return None
                if lower > self.MID:
                    return None if bytes(self.UID_B) in muted else uid_b_resp
            return None

        sm.send_rdm.side_effect = smart_send

        counts = []
        discover_all_devices(sm, SRC_UID, progress_callback=lambda n: counts.append(n))

        self.assertEqual(counts, list(range(1, len(counts) + 1)),
                         "Callback values must be 1, 2, 3, …")
        self.assertGreaterEqual(len(counts), 2)


class TestTransactionNumberIncrements(unittest.TestCase):
    """Every packet sent must use the next transaction number."""

    def test_tn_increments_per_packet(self):
        sm = Mock()
        sm.send_rdm.return_value = None  # empty line

        discover_all_devices(sm, SRC_UID)

        tns = []
        for c in sm.send_rdm.call_args_list:
            packet = c[0][0]
            tns.append(packet[15])  # TN at byte 15

        # Each successive TN should be (prev + 1) % 256
        for i in range(1, len(tns)):
            expected = (tns[i - 1] + 1) % 256
            self.assertEqual(
                tns[i], expected,
                msg=f"TN at call {i} expected {expected}, got {tns[i]}"
            )


class TestPathologicalSameUID(unittest.TestCase):
    """When lower == upper and a collision occurs, skip gracefully (no infinite loop)."""

    def test_single_address_collision_skipped(self):
        garbled = _garbled_response()
        sm = Mock()

        def smart_send(packet):
            pid = struct.unpack_from('>H', packet, 21)[0]
            if pid != DISC_UNIQUE_BRANCH:
                return None
            return garbled  # always garbled — simulates pathological case

        sm.send_rdm.side_effect = smart_send

        # Pass a tiny range so recursion terminates quickly
        found = []
        tn = [0]
        _tree_walk(sm, SRC_UID, 5, 5, found, tn, None)
        self.assertEqual(found, [])


if __name__ == '__main__':
    unittest.main()
