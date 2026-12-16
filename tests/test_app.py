from __future__ import annotations

import asyncio
import json
import os
import sqlite3

import pytest
from conftest import AKKU1_COLD, AKKU2_IDLE, IDENT_REGS, make_regs

from bmsvision import ha
from bmsvision.app import App
from bmsvision.store import Store


class FakePublisher:
    def __init__(self):
        self.discovery: dict[str, str] = {}
        self.states: dict[str, list[dict]] = {}
        self.availability: dict[str, list[bool]] = {}
        self.said_goodbye = False

    async def run(self):
        await asyncio.Event().wait()

    async def goodbye(self):
        self.said_goodbye = True

    def set_discovery(self, messages):
        self.discovery.update(messages)

    def publish_state(self, battery_id, payload):
        self.states.setdefault(battery_id, []).append(json.loads(payload))

    def set_availability(self, battery_id, online):
        self.availability.setdefault(battery_id, []).append(online)


class FakeReader:
    """Returns scripted register dumps; entries that are exceptions are raised."""

    def __init__(self, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls: list[tuple[str, bool]] = []

    async def __call__(self, battery, want_identity):
        self.calls.append((battery.id, want_identity))
        item = (
            self.script[battery.id].pop(0)
            if len(self.script[battery.id]) > 1
            else self.script[battery.id][0]
        )
        if isinstance(item, Exception):
            raise item
        return item, (IDENT_REGS if want_identity else None)


def make_app(cfg, script, publisher=None, store=None):
    from bmsvision.store import NullStore

    return App(
        cfg,
        reader=FakeReader(script),
        publisher=publisher or FakePublisher(),
        store=store or NullStore(),
    )


async def test_successful_poll_publishes_everything(cfg, tmp_path):
    cfg = type(cfg)(**{**cfg.__dict__, "health_file": str(tmp_path / "health")})
    app = make_app(cfg, {"akku1": [AKKU1_COLD], "akku2": [AKKU2_IDLE]})
    await app._poll_battery(app.runtimes[0])

    pub = app.publisher
    assert pub.availability == {"akku1": [True]}
    assert pub.states["akku1"][0]["voltage"] == 13.43
    assert any("/charging/config" in t for t in pub.discovery)
    assert all("akku2" not in t for t in pub.discovery)
    assert os.path.exists(cfg.health_file)


async def test_identity_is_requested_only_until_known(cfg):
    app = make_app(cfg, {"akku1": [AKKU1_COLD], "akku2": [AKKU2_IDLE]})
    await app._poll_battery(app.runtimes[0])
    await app._poll_battery(app.runtimes[0])
    assert app.reader.calls == [("akku1", True), ("akku1", False)]
    device = json.loads(next(iter(app.publisher.discovery.values())))["device"]
    assert device["sw_version"] == "B03T01"


async def test_discovery_is_published_once_while_nothing_changes(cfg):
    app = make_app(cfg, {"akku1": [AKKU1_COLD], "akku2": [AKKU2_IDLE]})

    published = []
    original = app.publisher.set_discovery
    app.publisher.set_discovery = lambda m: (published.append(len(m)), original(m))
    for _ in range(3):
        await app._poll_battery(app.runtimes[0])
    # First poll: identity arrives together with the data, so one discovery round.
    assert len(published) == 1


async def test_goes_offline_after_repeated_failures_and_recovers(cfg):
    script = {
        "akku1": [AKKU1_COLD, OSError("gone"), OSError("gone"), OSError("gone"), AKKU1_COLD],
        "akku2": [AKKU2_IDLE],
    }
    app = make_app(cfg, script)  # offline_after = 2
    rt = app.runtimes[0]
    for _ in range(5):
        await app._poll_battery(rt)
    # online, then offline once after the 2nd failure (not repeated on the 3rd), then online again
    assert app.publisher.availability["akku1"] == [True, False, True]
    assert rt.failures == 0


async def test_implausible_data_counts_as_failure(cfg):
    app = make_app(cfg, {"akku1": [make_regs(AKKU1_COLD, **{"00": 0})], "akku2": [AKKU2_IDLE]})
    await app._poll_battery(app.runtimes[0])
    assert app.runtimes[0].failures == 1
    assert "akku1" not in app.publisher.states


async def test_timeout_counts_as_failure(cfg):
    class Hanging:
        async def __call__(self, battery, want_identity):
            await asyncio.sleep(60)

    cfg = type(cfg)(**{**cfg.__dict__, "poll_timeout": 0.05})
    app = App(cfg, reader=Hanging(), publisher=FakePublisher())
    await app._poll_battery(app.runtimes[0])
    assert app.runtimes[0].failures == 1


async def test_store_keeps_raw_registers(cfg, tmp_path):
    store = Store(str(tmp_path / "log.db"), retention_days=1)
    app = make_app(cfg, {"akku1": [AKKU1_COLD], "akku2": [AKKU2_IDLE]}, store=store)
    await app._poll_battery(app.runtimes[0])
    row = (
        sqlite3.connect(tmp_path / "log.db")
        .execute("select battery, regs from readings")
        .fetchone()
    )
    assert row[0] == "akku1"
    assert json.loads(row[1]) == AKKU1_COLD

    # old rows are pruned
    store._db.execute("update readings set ts = ts - 86400 * 3")
    store.prune()
    assert (
        sqlite3.connect(tmp_path / "log.db").execute("select count(*) from readings").fetchone()[0]
        == 0
    )


async def test_run_loop_polls_all_batteries_and_shuts_down_cleanly(cfg):
    app = make_app(cfg, {"akku1": [AKKU1_COLD], "akku2": [AKKU2_IDLE]})
    stop = asyncio.Event()
    task = asyncio.create_task(app.run(stop))
    for _ in range(100):
        await asyncio.sleep(0.05)
        if len(app.publisher.states) == 2:
            break
    stop.set()
    await asyncio.wait_for(task, 5)

    assert set(app.publisher.states) == {"akku1", "akku2"}
    assert app.publisher.said_goodbye
    # availability starts offline until the first successful read
    assert app.publisher.availability["akku1"][:2] == [False, True]


async def test_run_propagates_a_crashed_task(cfg):
    class Broken(FakePublisher):
        async def run(self):
            raise RuntimeError("boom")

    app = make_app(cfg, {"akku1": [AKKU1_COLD], "akku2": [AKKU2_IDLE]}, publisher=Broken())
    with pytest.raises(RuntimeError, match="boom"):
        await asyncio.wait_for(app.run(asyncio.Event()), 5)
    assert app.publisher.said_goodbye


def test_state_payload_is_what_discovery_expects(cfg):
    """Every key a template reads is present in the published state document."""
    from bmsvision import protocol

    state = protocol.decode(AKKU1_COLD)
    data = json.loads(ha.state_payload(state, __import__("datetime").datetime.now()))
    for spec in ha.entity_specs("fi", len(state.cells_mv)):
        assert spec.key in data
