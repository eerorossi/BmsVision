"""Publisher against a real MQTT broker (amqtt, in-process)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket

import aiomqtt
import pytest

pytest.importorskip("amqtt")
from amqtt.broker import Broker  # noqa: E402

from bmsvision import ha  # noqa: E402
from bmsvision.config import Battery  # noqa: E402


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextlib.asynccontextmanager
async def broker(port: int):
    config = {
        "listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{port}"}},
        "plugins": {
            "amqtt.plugins.authentication.AnonymousAuthPlugin": {"allow_anonymous": True},
        },
    }
    instance = Broker(config)
    await instance.start()
    try:
        yield instance
    finally:
        await instance.shutdown()


async def collect(port: int, topics: list[str], seconds: float) -> dict[str, str]:
    """Subscribe, wait, and return the last payload per topic (retained messages included)."""
    seen: dict[str, str] = {}
    async with aiomqtt.Client("127.0.0.1", port) as client:
        for topic in topics:
            await client.subscribe(topic)

        async def read():
            async for message in client.messages:
                seen[str(message.topic)] = bytes(message.payload).decode()

        task = asyncio.create_task(read())
        await asyncio.sleep(seconds)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    return seen


async def wait_for(predicate, timeout=10.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("condition not reached in time")


@pytest.fixture
def make_publisher(cfg):
    def factory(port: int) -> ha.Publisher:
        return ha.Publisher(type(cfg)(**{**cfg.__dict__, "mqtt_port": port}))

    return factory


BATTERY = Battery("akku1", "6C:B2:FD:84:41:B7")


async def test_publishes_status_discovery_state_and_availability(cfg, make_publisher):
    port = free_port()
    async with broker(port):
        publisher = make_publisher(port)
        publisher.set_availability("akku1", True)
        publisher.set_discovery(ha.discovery_messages(cfg, BATTERY, 4, None))
        publisher.publish_state("akku1", '{"voltage":13.4}')
        task = asyncio.create_task(publisher.run())
        try:
            await asyncio.sleep(1.0)
            seen = await collect(port, ["bmsvision/#", "homeassistant/#"], 1.0)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    assert seen["bmsvision/status"] == "online"
    assert seen["bmsvision/akku1/availability"] == "online"
    assert seen["bmsvision/akku1/state"] == '{"voltage":13.4}'
    config = json.loads(seen["homeassistant/sensor/bmsvision_akku1/voltage/config"])
    assert config["unique_id"] == "bmsvision_akku1_voltage"


async def test_goodbye_marks_app_offline(cfg, make_publisher):
    port = free_port()
    async with broker(port):
        publisher = make_publisher(port)
        task = asyncio.create_task(publisher.run())
        try:
            await wait_for(lambda: publisher._client is not None)
            await asyncio.sleep(0.3)
            await publisher.goodbye()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        seen = await collect(port, ["bmsvision/status"], 0.8)
    assert seen["bmsvision/status"] == "offline"


async def test_republishes_everything_when_home_assistant_restarts(cfg, make_publisher):
    port = free_port()
    async with broker(port):
        publisher = make_publisher(port)
        publisher.set_discovery(ha.discovery_messages(cfg, BATTERY, 4, None))
        task = asyncio.create_task(publisher.run())
        try:
            await asyncio.sleep(1.0)
            # Watch live traffic; Home Assistant announces its birth.
            received: list[str] = []
            async with aiomqtt.Client("127.0.0.1", port) as watcher:
                await watcher.subscribe("homeassistant/sensor/#")

                async def read():
                    async for message in watcher.messages:
                        received.append(str(message.topic))

                reader = asyncio.create_task(read())
                await asyncio.sleep(0.5)
                received.clear()  # drop retained replay from subscribing
                async with aiomqtt.Client("127.0.0.1", port) as ha_client:
                    await ha_client.publish("homeassistant/status", "online")
                last = "homeassistant/sensor/bmsvision_akku1/voltage/config"
                await wait_for(lambda: last in received)
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    assert "homeassistant/sensor/bmsvision_akku1/voltage/config" in received


async def test_connects_when_the_broker_comes_up_late(cfg, make_publisher):
    port = free_port()
    publisher = make_publisher(port)
    publisher.publish_state("akku1", '{"voltage":13.1}')
    task = asyncio.create_task(publisher.run())
    try:
        await asyncio.sleep(1.5)  # broker is down, publisher is retrying
        async with broker(port):
            await wait_for(lambda: publisher._client is not None, timeout=15)
            await asyncio.sleep(1.0)
            seen = await collect(port, ["bmsvision/#"], 1.0)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert seen["bmsvision/akku1/state"] == '{"voltage":13.1}'


async def test_state_updates_are_delivered_while_connected(cfg, make_publisher):
    port = free_port()
    async with broker(port):
        publisher = make_publisher(port)
        task = asyncio.create_task(publisher.run())
        try:
            await wait_for(lambda: publisher._client is not None)
            await asyncio.sleep(0.3)
            publisher.publish_state("akku1", '{"voltage":13.2}')
            await asyncio.sleep(0.5)
            publisher.publish_state("akku1", '{"voltage":13.3}')
            await asyncio.sleep(0.8)
            seen = await collect(port, ["bmsvision/akku1/state"], 0.8)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    assert seen["bmsvision/akku1/state"] == '{"voltage":13.3}'
