"""
Unit tests for Enttec USB Pro frame encoding/decoding.
"""

import pytest
from hardware.enttec_driver import (
    EnttecFrameError,
    build_frame,
    parse_frame,
    build_rdm_send_frame,
    build_dmx_send_frame,
    build_get_params_frame,
)


class TestBuildFrame:
    """Tests for build_frame function."""

    def test_build_frame_empty_data(self):
        """Test building a frame with empty data."""
        frame = build_frame(label=14, data=b'')
        # Expected: 0x7E 0x0E 0x00 0x00 0xE7
        assert frame == bytes([0x7E, 0x0E, 0x00, 0x00, 0xE7])

    def test_build_frame_single_byte(self):
        """Test building a frame with single byte of data."""
        frame = build_frame(label=6, data=bytes([0x00]))
        # Expected: 0x7E 0x06 0x01 0x00 [0x00] 0xE7
        assert frame == bytes([0x7E, 0x06, 0x01, 0x00, 0x00, 0xE7])

    def test_build_frame_multiple_bytes(self):
        """Test building a frame with multiple bytes of data."""
        data = bytes([0x01, 0x02, 0x03, 0x04, 0x05])
        frame = build_frame(label=11, data=data)
        # Expected: 0x7E 0x0B 0x05 0x00 [data] 0xE7
        assert frame == bytes([0x7E, 0x0B, 0x05, 0x00]) + data + bytes([0xE7])

    def test_build_frame_length_encoding_little_endian(self):
        """Test that length is encoded in little-endian format."""
        # Create data of length 256 (0x0100 in big-endian, 0x00 0x01 in little-endian)
        data = bytes(range(256))
        frame = build_frame(label=1, data=data)
        # Length bytes should be: LSB=0x00, MSB=0x01
        assert frame[2] == 0x00  # LSB
        assert frame[3] == 0x01  # MSB
        assert frame[0] == 0x7E  # SOF
        assert frame[-1] == 0xE7  # EOF

    def test_build_frame_structure(self):
        """Test overall frame structure."""
        data = bytes([0xAA, 0xBB, 0xCC])
        frame = build_frame(label=7, data=data)
        # Frame: SOF[0] + label[1] + len_lsb[2] + len_msb[3] + data[4..] + EOF[-1]
        assert frame[0] == 0x7E
        assert frame[1] == 7
        assert frame[2] == 3  # length LSB
        assert frame[3] == 0  # length MSB
        assert frame[4:7] == data
        assert frame[-1] == 0xE7

    def test_build_frame_dmx_sized_data(self):
        """Test building a frame with 512-byte DMX data plus start code."""
        dmx_data = bytes(range(256)) + bytes(range(256))  # 512 bytes
        start_code = bytes([0x00])
        payload = start_code + dmx_data
        frame = build_frame(label=6, data=payload)
        # Total payload is 513 bytes
        assert frame[2] == 0x01  # LSB of 513
        assert frame[3] == 0x02  # MSB of 513 (513 = 0x0201)


class TestParseFrame:
    """Tests for parse_frame function."""

    def test_parse_frame_empty_data(self):
        """Test parsing a frame with empty data."""
        frame = bytes([0x7E, 0x0E, 0x00, 0x00, 0xE7])
        label, data = parse_frame(frame)
        assert label == 0x0E
        assert data == b''

    def test_parse_frame_single_byte(self):
        """Test parsing a frame with single byte of data."""
        frame = bytes([0x7E, 0x06, 0x01, 0x00, 0x42, 0xE7])
        label, data = parse_frame(frame)
        assert label == 0x06
        assert data == bytes([0x42])

    def test_parse_frame_multiple_bytes(self):
        """Test parsing a frame with multiple bytes of data."""
        data_in = bytes([0x11, 0x22, 0x33, 0x44])
        frame = bytes([0x7E, 0x0B, 0x04, 0x00]) + data_in + bytes([0xE7])
        label, data_out = parse_frame(frame)
        assert label == 0x0B
        assert data_out == data_in

    def test_parse_frame_length_little_endian(self):
        """Test parsing frame with large length (>255)."""
        # Create frame with 256 bytes of data (0x0100 big-endian = 0x00 0x01 little-endian)
        data_in = bytes(range(256))
        frame = bytes([0x7E, 0x01, 0x00, 0x01]) + data_in + bytes([0xE7])
        label, data_out = parse_frame(frame)
        assert label == 0x01
        assert data_out == data_in
        assert len(data_out) == 256

    def test_parse_frame_missing_sof(self):
        """Test that missing SOF byte raises error."""
        frame = bytes([0x00, 0x0E, 0x00, 0x00, 0xE7])  # Wrong first byte
        with pytest.raises(EnttecFrameError, match="Missing SOF"):
            parse_frame(frame)

    def test_parse_frame_missing_eof(self):
        """Test that missing EOF byte raises error."""
        frame = bytes([0x7E, 0x0E, 0x00, 0x00, 0xFF])  # Wrong last byte
        with pytest.raises(EnttecFrameError, match="Missing EOF"):
            parse_frame(frame)

    def test_parse_frame_empty_input(self):
        """Test that empty input raises error."""
        with pytest.raises(EnttecFrameError, match="Empty input"):
            parse_frame(b'')

    def test_parse_frame_too_short(self):
        """Test that frame shorter than minimum raises error."""
        frame = bytes([0x7E, 0x0E, 0xE7])  # Only 3 bytes
        with pytest.raises(EnttecFrameError, match="too short"):
            parse_frame(frame)

    def test_parse_frame_length_mismatch(self):
        """Test that length mismatch raises error."""
        # Frame says 5 bytes of data but only has 3
        frame = bytes([0x7E, 0x0B, 0x05, 0x00, 0xAA, 0xBB, 0xCC, 0xE7])
        with pytest.raises(EnttecFrameError, match="Length mismatch"):
            parse_frame(frame)

    def test_parse_frame_length_mismatch_too_many(self):
        """Test length mismatch when frame has more data than declared."""
        # Frame says 2 bytes of data but has 4
        frame = bytes([0x7E, 0x0B, 0x02, 0x00, 0xAA, 0xBB, 0xCC, 0xDD, 0xE7])
        with pytest.raises(EnttecFrameError, match="Length mismatch"):
            parse_frame(frame)


class TestRoundTrip:
    """Tests for round-trip encoding/decoding."""

    def test_roundtrip_empty(self):
        """Test encoding and decoding with no data."""
        frame = build_frame(label=14, data=b'')
        label, data = parse_frame(frame)
        assert label == 14
        assert data == b''

    def test_roundtrip_single_byte(self):
        """Test round-trip with single byte."""
        original_label = 6
        original_data = bytes([0xFF])
        frame = build_frame(original_label, original_data)
        parsed_label, parsed_data = parse_frame(frame)
        assert parsed_label == original_label
        assert parsed_data == original_data

    def test_roundtrip_multiple_bytes(self):
        """Test round-trip with multiple bytes."""
        original_label = 11
        original_data = bytes([0x00, 0x11, 0x22, 0x33, 0x44, 0x55])
        frame = build_frame(original_label, original_data)
        parsed_label, parsed_data = parse_frame(frame)
        assert parsed_label == original_label
        assert parsed_data == original_data

    def test_roundtrip_dmx_sized(self):
        """Test round-trip with 513 bytes (DMX start code + 512 channels)."""
        original_label = 6
        original_data = bytes([0x00]) + bytes(range(256)) + bytes(range(256))
        frame = build_frame(original_label, original_data)
        parsed_label, parsed_data = parse_frame(frame)
        assert parsed_label == original_label
        assert parsed_data == original_data


class TestBuildRDMSendFrame:
    """Tests for build_rdm_send_frame."""

    def test_build_rdm_send_frame_empty(self):
        """Test building RDM send frame with empty packet."""
        frame = build_rdm_send_frame(b'')
        # Should use label 11
        assert frame[0] == 0x7E
        assert frame[1] == 11
        assert frame[-1] == 0xE7

    def test_build_rdm_send_frame_with_data(self):
        """Test building RDM send frame with data."""
        rdm_data = bytes([0xCC, 0x01, 0x02, 0x03])
        frame = build_rdm_send_frame(rdm_data)
        label, data = parse_frame(frame)
        assert label == 11
        assert data == rdm_data

    def test_build_rdm_send_frame_uses_label_11(self):
        """Test that RDM frame uses correct label (11)."""
        frame = build_rdm_send_frame(bytes([0xAA]))
        assert frame[1] == 11  # Label should be 11


class TestBuildDMXSendFrame:
    """Tests for build_dmx_send_frame."""

    def test_build_dmx_send_frame_adds_start_code(self):
        """Test that DMX frame adds start code."""
        dmx_data = bytes([0x01, 0x02, 0x03])
        frame = build_dmx_send_frame(dmx_data)
        label, data = parse_frame(frame)
        assert label == 6
        # First byte should be start code 0x00
        assert data[0] == 0x00
        # Rest should be original data
        assert data[1:] == dmx_data

    def test_build_dmx_send_frame_uses_label_6(self):
        """Test that DMX frame uses correct label (6)."""
        frame = build_dmx_send_frame(bytes([0x00] * 512))
        assert frame[1] == 6  # Label should be 6

    def test_build_dmx_send_frame_full_512_channels(self):
        """Test building DMX frame with full 512 channels."""
        dmx_data = bytes(range(256)) + bytes(range(256))  # 512 bytes
        frame = build_dmx_send_frame(dmx_data)
        label, data = parse_frame(frame)
        assert label == 6
        # Total should be 513 bytes (start code + 512 channels)
        assert len(data) == 513
        assert data[0] == 0x00
        assert data[1:] == dmx_data

    def test_build_dmx_send_frame_single_channel(self):
        """Test building DMX frame with single channel."""
        dmx_data = bytes([0xFF])
        frame = build_dmx_send_frame(dmx_data)
        label, data = parse_frame(frame)
        assert label == 6
        assert data == bytes([0x00, 0xFF])


class TestBuildGetParamsFrame:
    """Tests for build_get_params_frame."""

    def test_build_get_params_frame(self):
        """Test building get params frame."""
        frame = build_get_params_frame()
        assert frame[0] == 0x7E
        assert frame[1] == 14  # Label 14
        assert frame[2] == 0x00  # Length LSB
        assert frame[3] == 0x00  # Length MSB
        assert frame[-1] == 0xE7

    def test_build_get_params_frame_empty_data(self):
        """Test that get params frame has empty data."""
        frame = build_get_params_frame()
        label, data = parse_frame(frame)
        assert label == 14
        assert data == b''

    def test_build_get_params_frame_uses_label_14(self):
        """Test that get params uses correct label (14)."""
        frame = build_get_params_frame()
        assert frame[1] == 14  # Label should be 14


class TestEdgeCases:
    """Tests for edge cases and special scenarios."""

    def test_label_edge_values(self):
        """Test with edge case label values."""
        # Test with 0x00 label
        frame = build_frame(0x00, bytes([0xAA]))
        label, data = parse_frame(frame)
        assert label == 0x00
        assert data == bytes([0xAA])

        # Test with 0xFF label
        frame = build_frame(0xFF, bytes([0xBB]))
        label, data = parse_frame(frame)
        assert label == 0xFF
        assert data == bytes([0xBB])

    def test_max_length_data(self):
        """Test with large data payload (10000 bytes)."""
        # Create 10000 bytes of data with recognizable pattern
        data = (bytes(range(256)) * 40)[:10000]
        assert len(data) == 10000
        frame = build_frame(1, data)
        label, parsed_data = parse_frame(frame)
        assert label == 1
        assert parsed_data == data

    def test_parse_frame_extracts_before_first_eof(self):
        """Test that parse finds and uses first EOF byte."""
        # Valid frame: 0x7E 0x0E 0x01 0x00 0xAA 0xE7
        # The 0xE7 at position 5 should be the EOF
        valid_frame = bytes([0x7E, 0x0E, 0x01, 0x00, 0xAA, 0xE7])
        label, data = parse_frame(valid_frame)
        assert label == 0x0E
        assert data == bytes([0xAA])

    def test_zero_data_bytes(self):
        """Test with data containing zero bytes."""
        data = bytes([0x00, 0x00, 0x00])
        frame = build_frame(5, data)
        label, parsed_data = parse_frame(frame)
        assert label == 5
        assert parsed_data == data


if __name__ == '__main__':
    pytest.main([__file__, '-v'])
