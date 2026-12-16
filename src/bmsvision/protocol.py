"""Modbus-RTU-over-BLE protocol of the Tuner168 BLE module in Vision LiFePO4 batteries.

The BLE module is a transparent bridge to the BMS. The BMS answers Modbus RTU function 03
(read holding registers) at slave address 1. Only reading is implemented: nothing in this
package ever writes to the battery.

Register map (all 16-bit, big endian). "verified" means confirmed against real batteries,
"inferred" means deduced from behaviour and not documented by the manufacturer.

    0x00        pack voltage, 0.01 V                                      verified
    0x01        current, signed, 0.1 A, + charge / - discharge            verified (+-10 % vs shunt)
    0x02..      cell voltages, mV (count in 0x24)                         verified
    0x12-0x14   temperatures, signed degrees C                            verified
    0x18        state of charge, %                                        verified
    0x19        flags: bit0 charging, bit1 discharging,                   verified
                bit2 (0x0004) low-temperature charge protection           inferred
    0x1B        flags 2: 0x0400 low-temperature charge protection         inferred
    0x24        number of cells                                           inferred
    0x69..0x77  ASCII model string and firmware                           verified

The registers of the charge/discharge FETs themselves have not been found yet.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

SLAVE = 1
FUNCTION_READ = 3

#: Register blocks read on every poll (start, count).
BLOCKS: tuple[tuple[int, int], ...] = ((0x0000, 16), (0x0010, 16), (0x0020, 16))
#: Model/firmware text, read once per battery.
IDENT_BLOCK: tuple[int, int] = (0x0069, 15)

CURRENT_UNIT_A = 0.1

REG_VOLTAGE = 0x00
REG_CURRENT = 0x01
REG_CELLS = 0x02
REG_TEMPS = (0x12, 0x13, 0x14)
REG_SOC = 0x18
REG_FLAGS = 0x19
REG_FLAGS2 = 0x1B
REG_CELL_COUNT = 0x24

FLAG_CHARGING = 0x0001
FLAG_DISCHARGING = 0x0002
FLAG_COLD = 0x0004
FLAG2_COLD = 0x0400

DEFAULT_CELLS = 4


class FrameError(Exception):
    """A response frame was incomplete, corrupt or an error reply."""


class ValueRangeError(ValueError):
    """Decoded values are physically implausible (treated as a bad read)."""


def crc16(data: bytes) -> bytes:
    """Modbus CRC-16, low byte first."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return bytes([crc & 0xFF, crc >> 8])


def build_read_request(start: int, count: int, slave: int = SLAVE) -> bytes:
    frame = bytes([slave, FUNCTION_READ, start >> 8, start & 0xFF, count >> 8, count & 0xFF])
    return frame + crc16(frame)


def response_length(count: int) -> int:
    return 5 + 2 * count


def parse_read_response(frame: bytes, count: int, slave: int = SLAVE) -> list[int]:
    """Validate a read response and return its registers."""
    if len(frame) >= 5 and frame[1] & 0x80:
        raise FrameError(f"Modbus exception reply, code {frame[2]:#04x}")
    expected = response_length(count)
    if len(frame) != expected:
        raise FrameError(f"expected {expected} bytes, got {len(frame)}")
    if frame[0] != slave or frame[1] != FUNCTION_READ:
        raise FrameError(f"unexpected header {frame[0]:#04x} {frame[1]:#04x}")
    if frame[2] != 2 * count:
        raise FrameError(f"unexpected byte count {frame[2]}")
    if crc16(frame[:-2]) != frame[-2:]:
        raise FrameError("CRC mismatch")
    return list(struct.unpack(f">{count}H", frame[3:-2]))


def _signed(value: int) -> int:
    return value - 0x10000 if value >= 0x8000 else value


@dataclass(frozen=True)
class BatteryState:
    voltage: float
    current: float
    soc: int
    temperatures: tuple[int, int, int]
    cells_mv: tuple[int, ...]
    flags: int
    flags2: int

    @property
    def power(self) -> float:
        return self.voltage * self.current

    @property
    def cell_min(self) -> int:
        return min(self.cells_mv)

    @property
    def cell_max(self) -> int:
        return max(self.cells_mv)

    @property
    def cell_delta(self) -> int:
        return self.cell_max - self.cell_min

    @property
    def charging(self) -> bool:
        return bool(self.flags & FLAG_CHARGING)

    @property
    def discharging(self) -> bool:
        return bool(self.flags & FLAG_DISCHARGING)

    @property
    def cold_protection(self) -> bool:
        return bool(self.flags & FLAG_COLD or self.flags2 & FLAG2_COLD)

    @property
    def charge_allowed(self) -> bool:
        """Derived: charging is allowed unless the low-temperature protection is active."""
        return not self.cold_protection

    @property
    def flags_text(self) -> str:
        return f"{self.flags:04x}/{self.flags2:04x}"


def decode(regs: list[int]) -> BatteryState:
    """Decode registers 0x00..0x2F into a validated :class:`BatteryState`."""
    if len(regs) < 0x30:
        raise ValueRangeError(f"need 48 registers, got {len(regs)}")
    cell_count = regs[REG_CELL_COUNT]
    if not 1 <= cell_count <= 14:
        cell_count = DEFAULT_CELLS
    cells = tuple(regs[REG_CELLS : REG_CELLS + cell_count])
    temps = tuple(_signed(regs[r]) for r in REG_TEMPS)
    state = BatteryState(
        voltage=regs[REG_VOLTAGE] / 100,
        current=_signed(regs[REG_CURRENT]) * CURRENT_UNIT_A,
        soc=regs[REG_SOC],
        temperatures=(temps[0], temps[1], temps[2]),
        cells_mv=cells,
        flags=regs[REG_FLAGS],
        flags2=regs[REG_FLAGS2],
    )
    if not 5.0 <= state.voltage <= 20.0:
        raise ValueRangeError(f"implausible pack voltage {state.voltage} V")
    if any(not 1000 <= c <= 5000 for c in cells):
        raise ValueRangeError(f"implausible cell voltages {cells}")
    if any(not -50 <= t <= 120 for t in state.temperatures):
        raise ValueRangeError(f"implausible temperatures {state.temperatures}")
    if not 0 <= state.soc <= 100:
        raise ValueRangeError(f"implausible state of charge {state.soc}")
    return state


@dataclass(frozen=True)
class Identity:
    model: str
    firmware: str


def decode_identity(regs: list[int]) -> Identity:
    """Decode the ASCII model/firmware block (registers 0x69..0x77)."""
    raw = b"".join(struct.pack(">H", r) for r in regs)
    tokens = raw.decode("ascii", errors="ignore").replace("\x00", " ").split()
    if not tokens:
        return Identity("", "")
    return Identity(model=tokens[0], firmware=tokens[-1] if len(tokens) > 1 else "")
