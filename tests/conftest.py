"""Shared test data. The register dumps were read from real Vision LFP12-100SEV-BT batteries."""

from __future__ import annotations

import pytest

from bmsvision.config import Battery, Config

# akku1 on 2026-12-15 while cold (-6 C): idle, low-temperature charge protection active.
AKKU1_COLD = [
    1343, 0, 3361, 3361, 3360, 3350, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    0, 0, 65530, 65528, 65528, 0, 750, 100, 99, 32772, 0, 1024, 0, 0, 20, 0,
    0, 63488, 0, 0, 4, 1000, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0,
]  # fmt: skip

# akku2 on 2026-12-15 evening: warm enough, idle.
AKKU2_IDLE = [
    1352, 0, 3383, 3380, 3383, 3377, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0, 0, 750, 100, 98, 32772, 0, 1024, 0, 0, 35, 0,
    0, 0, 0, 0, 4, 1000, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0,
]  # fmt: skip

# Model/firmware text, registers 0x69..0x77.
IDENT_REGS = [
    0x4C46, 0x502D, 0x424C, 0x452D, 0x3453, 0x2D31, 0x3030, 0x4120,
    0x2020, 0x2020, 0x2020, 0x2020, 0x4230, 0x3354, 0x3031,
]  # fmt: skip


def make_regs(base: list[int], **overrides: int) -> list[int]:
    """Copy of a register dump with some registers replaced (keys are hex strings like '19')."""
    regs = list(base)
    for key, value in overrides.items():
        regs[int(key, 16)] = value
    return regs


@pytest.fixture
def cfg() -> Config:
    return Config(
        batteries=(
            Battery("akku1", "6C:B2:FD:84:41:B7"),
            Battery("akku2", "6C:B2:FD:84:43:6B"),
        ),
        mqtt_host="127.0.0.1",
        poll_interval=0.05,
        poll_timeout=2.0,
        offline_after=2,
        health_file="/nonexistent-dir/health",
    )
