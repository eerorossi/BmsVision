from __future__ import annotations

import pytest
from conftest import AKKU1_COLD, AKKU2_IDLE, IDENT_REGS, make_regs

from bmsvision import protocol


def test_read_request_matches_real_frame():
    # Captured from a real battery: read 16 registers from 0x0000.
    assert protocol.build_read_request(0, 16) == bytes.fromhex("0103000000104406")


def test_parse_real_response():
    frame = bytes.fromhex(
        "010320" + "0540" + "0000" + "0d24" + "0d24" + "0d21" + "0d17" + "00" * 20 + "41b6"
    )
    regs = protocol.parse_read_response(frame, 16)
    assert regs[0] == 0x0540
    assert regs[2:6] == [0x0D24, 0x0D24, 0x0D21, 0x0D17]
    assert len(regs) == 16


def test_parse_rejects_bad_frames():
    good = bytes.fromhex(
        "010320" + "0540" + "0000" + "0d24" * 2 + "0d21" + "0d17" + "00" * 20 + "41b6"
    )
    corrupt = good[:-1] + b"\x00"
    with pytest.raises(protocol.FrameError, match="CRC"):
        protocol.parse_read_response(corrupt, 16)
    with pytest.raises(protocol.FrameError, match="expected"):
        protocol.parse_read_response(good[:-3], 16)
    error_reply = bytes([1, 0x83, 2]) + protocol.crc16(bytes([1, 0x83, 2]))
    with pytest.raises(protocol.FrameError, match="exception"):
        protocol.parse_read_response(error_reply, 16)
    with pytest.raises(protocol.FrameError):
        protocol.parse_read_response(b"", 16)


def test_decode_cold_battery():
    state = protocol.decode(AKKU1_COLD)
    assert state.voltage == pytest.approx(13.43)
    assert state.current == 0
    assert state.soc == 99
    assert state.temperatures == (-6, -8, -8)
    assert state.cells_mv == (3361, 3361, 3360, 3350)
    assert state.cell_min == 3350
    assert state.cell_max == 3361
    assert state.cell_delta == 11
    assert state.flags_text == "8004/0400"
    assert state.cold_protection
    assert not state.charge_allowed
    assert not state.charging
    assert not state.discharging


def test_decode_warm_idle_battery():
    state = protocol.decode(AKKU2_IDLE)
    assert state.temperatures == (0, 0, 0)
    assert state.soc == 98


@pytest.mark.parametrize(
    ("flags", "flags2", "charging", "discharging", "allowed"),
    [
        (0x0000, 0x0000, False, False, True),
        (0x0001, 0x0000, True, False, True),  # charging, seen at +9 C
        (0x8001, 0x0000, True, False, True),  # charging right after the cold protection released
        (0x0002, 0x0000, False, True, True),  # discharging
        (0x8004, 0x0400, False, False, False),  # cold protection
        (0x8002, 0x0400, False, True, False),
    ],
)
def test_flags(flags, flags2, charging, discharging, allowed):
    state = protocol.decode(make_regs(AKKU2_IDLE, **{"19": flags, "1b": flags2}))
    assert state.charging is charging
    assert state.discharging is discharging
    assert state.charge_allowed is allowed


def test_current_sign_and_scale():
    # Both batteries showed 65525 (= -11) while discharging about 1.1 A each.
    state = protocol.decode(make_regs(AKKU2_IDLE, **{"01": 65525, "19": 2}))
    assert state.current == pytest.approx(-1.1)
    assert state.power == pytest.approx(-1.1 * 13.52)
    charging = protocol.decode(make_regs(AKKU2_IDLE, **{"01": 29, "19": 1}))
    assert charging.current == pytest.approx(2.9)


def test_cell_count_comes_from_register():
    assert len(protocol.decode(AKKU1_COLD).cells_mv) == 4
    garbage_count = make_regs(AKKU1_COLD, **{"24": 0})
    assert len(protocol.decode(garbage_count).cells_mv) == protocol.DEFAULT_CELLS


@pytest.mark.parametrize(
    "overrides",
    [
        {"00": 0},  # pack voltage 0 V
        {"00": 5000},  # 50 V
        {"02": 0},  # a cell at 0 mV
        {"18": 250},  # SOC 250 %
        {"12": 30000},  # temperature 30000 C
    ],
)
def test_implausible_values_are_rejected(overrides):
    with pytest.raises(protocol.ValueRangeError):
        protocol.decode(make_regs(AKKU1_COLD, **overrides))


def test_decode_requires_full_dump():
    with pytest.raises(protocol.ValueRangeError):
        protocol.decode(AKKU1_COLD[:16])


def test_identity():
    identity = protocol.decode_identity(IDENT_REGS)
    assert identity.model == "LFP-BLE-4S-100A"
    assert identity.firmware == "B03T01"
    assert protocol.decode_identity([0] * 15) == protocol.Identity("", "")


def test_extra_values_from_manufacturer_app_registers():
    state = protocol.decode(AKKU1_COLD)
    assert state.soh == 100
    assert state.max_charge_current == pytest.approx(75.0)
    assert state.design_capacity == pytest.approx(100.0)
    assert state.cycles == 20
    assert state.faults == 0
    assert state.protection is True


def test_cycle_counter_is_32_bit_and_faults_are_bits():
    regs = make_regs(AKKU2_IDLE, **{"1d": 1, "1e": 2, "1c": 0x0014, "19": 0, "1b": 0})
    state = protocol.decode(regs)
    assert state.cycles == 65538
    assert state.faults == 0x14
    assert state.protection is False


def test_implausible_soh_is_rejected():
    with pytest.raises(protocol.ValueRangeError):
        protocol.decode(make_regs(AKKU2_IDLE, **{"17": 300}))
