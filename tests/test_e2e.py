"""Whole application with a fake battery reader, talking to a real MQTT broker."""

from __future__ import annotations

import asyncio
import json

import pytest
from conftest import AKKU1_COLD, AKKU2_IDLE, IDENT_REGS, make_regs
from test_publisher import broker, collect, free_port, wait_for

from bmsvision import ha
from bmsvision.app import App


class Reader:
    def __init__(self):
        self.regs = {"akku1": AKKU1_COLD, "akku2": AKKU2_IDLE}
        self.down: set[str] = set()

    async def __call__(self, battery, want_identity):
        if battery.id in self.down:
            raise OSError("battery not found")
        return self.regs[battery.id], (IDENT_REGS if want_identity else None)


async def test_two_batteries_end_to_end(cfg, tmp_path):
    port = free_port()
    cfg = type(cfg)(**{**cfg.__dict__, "mqtt_port": port, "health_file": str(tmp_path / "health")})
    reader = Reader()
    async with broker(port):
        app = App(cfg, reader=reader, publisher=ha.Publisher(cfg))
        stop = asyncio.Event()
        task = asyncio.create_task(app.run(stop))
        try:
            await wait_for(lambda: all(rt.online for rt in app.runtimes), timeout=15)
            await asyncio.sleep(1.0)
            seen = await collect(port, ["bmsvision/#", "homeassistant/#"], 1.0)

            # discovery for both devices, with the requested entities
            for battery in ("akku1", "akku2"):
                for key in ("current", "voltage", "temperature_1", "charge_allowed", "discharging"):
                    component = (
                        "binary_sensor" if key in {"charge_allowed", "discharging"} else "sensor"
                    )
                    topic = f"homeassistant/{component}/bmsvision_{battery}/{key}/config"
                    assert topic in seen, topic
                assert seen[f"bmsvision/{battery}/availability"] == "online"

            akku1 = json.loads(seen["bmsvision/akku1/state"])
            akku2 = json.loads(seen["bmsvision/akku2/state"])
            assert akku1["voltage"] == 13.43
            assert akku1["charge_allowed"] is False  # cold protection
            assert akku2["voltage"] == 13.52
            assert akku2["charge_allowed"] is False  # flags 8004 in this dump as well
            assert seen["bmsvision/status"] == "online"

            # a changed reading shows up
            reader.regs["akku1"] = make_regs(AKKU1_COLD, **{"01": 65525, "19": 2, "1b": 0})
            await asyncio.sleep(1.5)
            seen = await collect(port, ["bmsvision/akku1/state"], 0.8)
            state = json.loads(seen["bmsvision/akku1/state"])
            assert state["current"] == pytest.approx(-1.1)
            assert state["discharging"] is True
            assert state["charge_allowed"] is True

            # an unreachable battery goes unavailable, the other keeps working
            reader.down.add("akku1")
            await wait_for(lambda: not app.runtimes[0].online, timeout=10)
            await asyncio.sleep(0.8)
            seen = await collect(port, ["bmsvision/#"], 0.8)
            assert seen["bmsvision/akku1/availability"] == "offline"
            assert seen["bmsvision/akku2/availability"] == "online"
        finally:
            stop.set()
            await asyncio.wait_for(task, 10)

        # clean shutdown marks the whole app offline
        seen = await collect(port, ["bmsvision/status"], 0.8)
        assert seen["bmsvision/status"] == "offline"
