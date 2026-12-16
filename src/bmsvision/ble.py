"""Bluetooth access to the battery BMS (one short connection per poll)."""

from __future__ import annotations

import asyncio
import inspect
import logging
import sys

from bleak import BleakClient

from . import protocol
from .config import Battery

log = logging.getLogger(__name__)

WRITE_UUID = "00001001-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "00001002-0000-1000-8000-00805f9b34fb"


async def _close_stale_connection(mac: str) -> None:
    """Drop a connection BlueZ may still hold from a previous, killed process.

    A battery with a live connection stops advertising and then looks like it vanished.
    """
    if not sys.platform.startswith("linux"):
        return
    try:
        from bleak_retry_connector import close_stale_connections_by_address

        result = close_stale_connections_by_address(mac)
        if inspect.isawaitable(result):
            await result
    except Exception as exc:  # best effort only
        log.debug("Could not close stale connection to %s: %r", mac, exc)


async def _read_block(
    client: BleakClient, buf: bytearray, start: int, count: int, tries: int = 3
) -> list[int]:
    request = protocol.build_read_request(start, count)
    want = protocol.response_length(count)
    loop = asyncio.get_running_loop()
    last: Exception | None = None
    for attempt in range(tries):
        buf.clear()
        await client.write_gatt_char(WRITE_UUID, request, response=False)
        deadline = loop.time() + 3.0
        while loop.time() < deadline:
            if len(buf) >= want or (len(buf) >= 5 and buf[1] & 0x80):
                break
            await asyncio.sleep(0.05)
        try:
            return protocol.parse_read_response(bytes(buf), count)
        except protocol.FrameError as exc:
            last = exc
            log.debug("Block 0x%04X attempt %d failed: %s", start, attempt + 1, exc)
            await asyncio.sleep(0.5)
    raise protocol.FrameError(f"register block 0x{start:04X}: {last}")


class BmsReader:
    """Reads the register blocks of one battery per call.

    The connection is closed after every read, so the battery stays free for the phone app.
    """

    def __init__(self, adapter: str | None = None, connect_timeout: float = 20.0) -> None:
        self._adapter = adapter
        self._timeout = connect_timeout

    async def __call__(
        self, battery: Battery, want_identity: bool
    ) -> tuple[list[int], list[int] | None]:
        await _close_stale_connection(battery.mac)
        kwargs = {"adapter": self._adapter} if self._adapter else {}
        async with BleakClient(battery.mac, timeout=self._timeout, **kwargs) as client:
            buf = bytearray()
            await client.start_notify(NOTIFY_UUID, lambda _, data: buf.extend(data))
            regs: list[int] = []
            for start, count in protocol.BLOCKS:
                regs += await _read_block(client, buf, start, count)
                await asyncio.sleep(0.2)
            identity: list[int] | None = None
            if want_identity:
                try:
                    identity = await _read_block(client, buf, *protocol.IDENT_BLOCK)
                except protocol.FrameError as exc:
                    log.debug("%s: identity block not readable: %s", battery.id, exc)
            return regs, identity
