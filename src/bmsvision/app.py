"""Application: polls the batteries and hands the results to the publisher."""

from __future__ import annotations

import asyncio
import logging
import signal
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from . import ha, protocol
from .ble import BmsReader
from .config import Battery, Config
from .store import NullStore, Store, open_store

log = logging.getLogger(__name__)

Reader = Callable[[Battery, bool], Awaitable[tuple[list[int], list[int] | None]]]

SHUTDOWN_TIMEOUT = 10.0  # seconds allowed for each shutdown step


@dataclass
class _Runtime:
    battery: Battery
    failures: int = 0
    online: bool = False
    identity: protocol.Identity | None = None
    discovery_key: tuple | None = None


class App:
    def __init__(
        self,
        cfg: Config,
        reader: Reader | None = None,
        publisher: ha.Publisher | None = None,
        store: Store | NullStore | None = None,
    ) -> None:
        self.cfg = cfg
        self.reader: Reader = reader or BmsReader(cfg.adapter, cfg.connect_timeout)
        self.publisher = publisher or ha.Publisher(cfg)
        self.store = store if store is not None else open_store(cfg.db_path, cfg.db_retention_days)
        self.runtimes = [_Runtime(b) for b in cfg.batteries]
        self._last_prune = 0.0

    # -- lifecycle --

    async def run(self, stop: asyncio.Event | None = None) -> None:
        """Run until SIGINT/SIGTERM (or until ``stop`` is set)."""
        loop = asyncio.get_running_loop()
        if stop is None:
            stop = asyncio.Event()
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, stop.set)

        for rt in self.runtimes:
            self.publisher.set_availability(rt.battery.id, False)

        log.info(
            "BmsVision starting: %s",
            ", ".join(f"{r.battery.id} ({r.battery.mac})" for r in self.runtimes),
        )
        mqtt_task = asyncio.create_task(self.publisher.run(), name="mqtt")
        poll_task = asyncio.create_task(self._poll_loop(), name="poll")
        stop_task = asyncio.create_task(stop.wait(), name="stop")
        try:
            done, _ = await asyncio.wait(
                {mqtt_task, poll_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
            )
            crashed = [t for t in done if t is not stop_task]
        finally:
            log.info("Shutting down")
            # Every step is bounded so a stuck Bluetooth or MQTT call cannot block the shutdown.
            for task in (poll_task, stop_task):
                task.cancel()
            await asyncio.wait({poll_task, stop_task}, timeout=SHUTDOWN_TIMEOUT)
            await self.publisher.goodbye()
            mqtt_task.cancel()
            await asyncio.wait({mqtt_task}, timeout=SHUTDOWN_TIMEOUT)
            self.store.close()
        for task in crashed:
            task.result()  # re-raise the failure that ended the run

    # -- polling --

    async def _poll_loop(self) -> None:
        while True:
            started = time.monotonic()
            for index, rt in enumerate(self.runtimes):
                if index:
                    await asyncio.sleep(1.0)  # let BlueZ settle between connections
                await self._poll_battery(rt)
            self._maybe_prune()
            await asyncio.sleep(max(1.0, self.cfg.poll_interval - (time.monotonic() - started)))

    async def _poll_battery(self, rt: _Runtime) -> None:
        battery = rt.battery
        try:
            regs, ident = await asyncio.wait_for(
                self.reader(battery, rt.identity is None), self.cfg.poll_timeout
            )
            state = protocol.decode(regs)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._on_failure(rt, exc)
            return

        if ident is not None and rt.identity is None:
            rt.identity = protocol.decode_identity(ident)
            log.info("%s: %s %s", battery.id, rt.identity.model, rt.identity.firmware)

        key = (len(state.cells_mv), rt.identity)
        if key != rt.discovery_key:
            self.publisher.set_discovery(
                ha.discovery_messages(self.cfg, battery, len(state.cells_mv), rt.identity)
            )
            rt.discovery_key = key

        self.publisher.publish_state(battery.id, ha.state_payload(state, datetime.now(UTC)))
        self.publisher.set_availability(battery.id, True)
        if not rt.online:
            log.info(
                "%s: online (%.2f V, %.1f A, SOC %d %%)",
                battery.id,
                state.voltage,
                state.current,
                state.soc,
            )
        else:
            log.debug(
                "%s: %.2f V, %.1f A, SOC %d %%, %s",
                battery.id,
                state.voltage,
                state.current,
                state.soc,
                state.flags_text,
            )
        rt.online, rt.failures = True, 0
        self._touch_health()
        try:
            self.store.add(battery.id, regs)
        except Exception as exc:  # the log is diagnostics only; never stop polling over it
            log.warning("Could not write to the local database: %r", exc)

    def _on_failure(self, rt: _Runtime, exc: Exception) -> None:
        rt.failures += 1
        message = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        if rt.failures <= 3 or rt.failures % 10 == 0:
            log.warning("%s: read failed (%d in a row): %s", rt.battery.id, rt.failures, message)
        else:
            log.debug("%s: read failed (%d in a row): %s", rt.battery.id, rt.failures, message)
        if rt.failures >= self.cfg.offline_after and rt.online is not False:
            rt.online = False
            self.publisher.set_availability(rt.battery.id, False)
            log.warning("%s: marked offline after %d failed reads", rt.battery.id, rt.failures)

    # -- helpers --

    def _touch_health(self) -> None:
        try:
            with open(self.cfg.health_file, "w") as fh:
                fh.write(str(time.time()))
        except OSError as exc:
            log.debug("Could not write health file: %r", exc)

    def _maybe_prune(self) -> None:
        if time.monotonic() - self._last_prune > 3600:
            self._last_prune = time.monotonic()
            try:
                self.store.prune()
            except Exception as exc:
                log.warning("Could not prune the local database: %r", exc)
