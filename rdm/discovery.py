"""
RDM Binary Tree Walk Discovery

Implements the ANSI E1.20 DISC_UNIQUE_BRANCH binary-tree algorithm to enumerate
all RDM devices on a DMX line.

Public API
----------
discover_all_devices(serial_manager, src_uid, progress_callback=None) -> list[bytes]
"""

from rdm.constants import (
    BROADCAST_UID,
    CC_DISC_COMMAND,
    DISC_UNIQUE_BRANCH,
    DISC_MUTE,
    DISC_UN_MUTE,
)
from rdm.packet import build_packet, decode_disc_response, RDMDiscoveryError

# Alias to match spec naming used in docstrings / comments
PID_DISC_UNIQUE_BRANCH = DISC_UNIQUE_BRANCH
PID_DISC_MUTE = DISC_MUTE
PID_DISC_UN_MUTE = DISC_UN_MUTE


def discover_all_devices(serial_manager, src_uid: bytes, progress_callback=None) -> list:
    """
    Discover all RDM devices on the DMX line using the binary tree walk algorithm.

    Parameters
    ----------
    serial_manager   : SerialManager — hardware I/O interface (send_rdm)
    src_uid          : 6-byte controller UID
    progress_callback: optional callable(found_count: int) called after each new UID

    Returns
    -------
    list[bytes] — list of 6-byte UIDs found on the line (order: discovery order)
    """
    # Step 1: Broadcast DISC_UN_MUTE so every device starts unmuted (listening)
    unmute_packet = build_packet(
        BROADCAST_UID, src_uid, 0, CC_DISC_COMMAND, PID_DISC_UN_MUTE
    )
    serial_manager.send_rdm(unmute_packet)  # no response expected for broadcast unmute

    # Step 2: Recursive binary tree walk over the full 48-bit UID space
    found = []
    tn = [1]  # mutable transaction-number counter shared across recursion
    _tree_walk(serial_manager, src_uid, 0, 0xFFFFFFFFFFFF, found, tn, progress_callback)
    return found


def _tree_walk(serial_manager, src_uid: bytes, lower: int, upper: int,
               found: list, tn: list, progress_callback):
    """
    Send DISC_UNIQUE_BRANCH for UID range [lower, upper] and recurse.

    DISC_UNIQUE_BRANCH PD = lower (6 bytes BE) + upper (6 bytes BE) = 12 bytes.
    Destination UID is always BROADCAST_UID.

    The function handles three cases:
    - No response  → no devices in range, return immediately.
    - Clean decode → single device; mute it, record it, re-probe for stragglers.
    - RDMDiscoveryError (collision) → bisect and recurse both halves.
    """
    pd = lower.to_bytes(6, 'big') + upper.to_bytes(6, 'big')
    packet = build_packet(
        BROADCAST_UID, src_uid, tn[0] % 256, CC_DISC_COMMAND, PID_DISC_UNIQUE_BRANCH, pd
    )
    tn[0] += 1

    raw_response = serial_manager.send_rdm(packet)

    if raw_response is None:
        # No devices in this range
        return

    try:
        uid_bytes = decode_disc_response(raw_response)
        # --- Single device decoded cleanly ---

        # Mute this device so it stops responding to future DISC_UNIQUE_BRANCH
        mute_packet = build_packet(
            uid_bytes, src_uid, tn[0] % 256, CC_DISC_COMMAND, PID_DISC_MUTE
        )
        tn[0] += 1
        serial_manager.send_rdm(mute_packet)  # response ignored

        found.append(uid_bytes)
        if progress_callback:
            progress_callback(len(found))

        # Re-probe the same range: if another device shares timing it will answer
        pd2 = lower.to_bytes(6, 'big') + upper.to_bytes(6, 'big')
        recheck = build_packet(
            BROADCAST_UID, src_uid, tn[0] % 256, CC_DISC_COMMAND, PID_DISC_UNIQUE_BRANCH, pd2
        )
        tn[0] += 1
        recheck_response = serial_manager.send_rdm(recheck)

        if recheck_response is not None:
            # More devices remain in this range — bisect to separate them
            if lower < upper:
                mid = (lower + upper) // 2
                _tree_walk(serial_manager, src_uid, lower, mid, found, tn, progress_callback)
                _tree_walk(serial_manager, src_uid, mid + 1, upper, found, tn, progress_callback)

    except RDMDiscoveryError:
        # Collision: garbled response from multiple simultaneous responders
        if lower == upper:
            # Pathological: two devices share the exact same UID — skip
            return
        mid = (lower + upper) // 2
        _tree_walk(serial_manager, src_uid, lower, mid, found, tn, progress_callback)
        _tree_walk(serial_manager, src_uid, mid + 1, upper, found, tn, progress_callback)
