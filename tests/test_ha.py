from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from conftest import AKKU1_COLD, make_regs
from jinja2 import Template

from bmsvision import ha, protocol
from bmsvision.config import Battery

NOW = datetime(2026, 12, 16, 8, 43, 0, tzinfo=UTC)
BATTERY = Battery("akku1", "6C:B2:FD:84:41:B7")
IDENTITY = protocol.Identity("LFP-BLE-4S-100A", "B03T01")


def _render(config: dict, state_json: str) -> str:
    return Template(config["value_template"]).render(value_json=json.loads(state_json)).strip()


def test_state_payload_contents():
    state = protocol.decode(AKKU1_COLD)
    data = json.loads(ha.state_payload(state, NOW))
    assert data["voltage"] == 13.43
    assert data["current"] == 0
    assert data["soc"] == 99
    assert data["temperature_1"] == -6
    assert (data["cell_1"], data["cell_4"]) == (3361, 3350)
    assert data["cell_delta"] == 11
    assert data["charge_allowed"] is False
    assert data["flags"] == "8004/0400"
    assert data["protection"] is True
    assert (data["soh"], data["cycles"]) == (100, 20)
    assert data["max_charge_current"] == 75.0
    assert data["design_capacity"] == 100.0
    assert not any(data[f"fault_{n}"] for n in ("voltage", "current", "temperature", "imbalance"))
    assert data["last_update"] == "2026-12-16T08:43:00+00:00"


@pytest.mark.parametrize("language", ["fi", "en"])
def test_every_entity_renders_from_the_state_document(cfg, language):
    cfg = type(cfg)(**{**cfg.__dict__, "language": language})
    state = protocol.decode(AKKU1_COLD)
    state_json = ha.state_payload(state, NOW)
    messages = ha.discovery_messages(cfg, BATTERY, len(state.cells_mv), IDENTITY)

    for topic, raw in messages.items():
        config = json.loads(raw)
        value = _render(config, state_json)
        assert value not in {"", "None", "Undefined"}, topic
        if "payload_on" in config:
            assert value in {config["payload_on"], config["payload_off"]}, topic


def test_discovery_layout(cfg):
    messages = ha.discovery_messages(cfg, BATTERY, 4, IDENTITY)
    configs = {t: json.loads(p) for t, p in messages.items()}

    # topics follow <prefix>/<component>/<node>/<object>/config
    assert "homeassistant/sensor/bmsvision_akku1/voltage/config" in configs
    assert "homeassistant/binary_sensor/bmsvision_akku1/charging/config" in configs

    unique_ids = [c["unique_id"] for c in configs.values()]
    assert len(unique_ids) == len(set(unique_ids))
    assert all(uid.startswith("bmsvision_akku1_") for uid in unique_ids)

    # one device, with firmware info and the Bluetooth address
    devices = {json.dumps(c["device"], sort_keys=True) for c in configs.values()}
    assert len(devices) == 1
    device = next(iter(configs.values()))["device"]
    assert device["identifiers"] == ["bmsvision_akku1"]
    assert device["sw_version"] == "B03T01"
    assert device["hw_version"] == "LFP-BLE-4S-100A"
    assert device["connections"] == [["bluetooth", "6c:b2:fd:84:41:b7"]]

    # availability needs both the app and the battery to be up
    for c in configs.values():
        assert c["availability_mode"] == "all"
        assert [a["topic"] for a in c["availability"]] == [
            "bmsvision/status",
            "bmsvision/akku1/availability",
        ]
        assert c["state_topic"] == "bmsvision/akku1/state"


def test_requested_entities_exist(cfg):
    """Current, voltage, temperature and charge/discharge state for every battery."""
    keys = {t.split("/")[-2] for t in ha.discovery_messages(cfg, BATTERY, 4, IDENTITY)}
    assert {"current", "voltage", "temperature_1", "temperature_2"} <= keys
    assert {"charge_allowed", "charging", "discharging"} <= keys
    assert {"soc", "power", "cell_min", "cell_max", "cell_delta", "cell_1", "cell_4"} <= keys
    assert "cell_5" not in keys
    assert {"protection", "soh", "cycles", "max_charge_current", "design_capacity"} <= keys
    assert {"fault_voltage", "fault_current", "fault_temperature", "fault_imbalance"} <= keys


def test_attributes(cfg):
    configs = {
        t.split("/")[-2]: json.loads(p)
        for t, p in ha.discovery_messages(cfg, BATTERY, 4, IDENTITY).items()
    }
    assert configs["voltage"]["device_class"] == "voltage"
    assert configs["voltage"]["unit_of_measurement"] == "V"
    assert configs["current"]["unit_of_measurement"] == "A"
    assert configs["temperature_1"]["unit_of_measurement"] == "°C"
    assert configs["charging"]["device_class"] == "battery_charging"
    assert configs["temperature_3"]["enabled_by_default"] is False
    assert "enabled_by_default" not in configs["temperature_2"]
    assert configs["cell_1"]["entity_category"] == "diagnostic"
    assert configs["last_update"]["device_class"] == "timestamp"
    assert configs["voltage"]["name"] == "Jännite"


def test_cell_count_follows_battery(cfg):
    keys = {t.split("/")[-2] for t in ha.discovery_messages(cfg, BATTERY, 8, None)}
    assert "cell_8" in keys
    assert (
        "sw_version"
        not in next(
            iter(json.loads(p) for p in ha.discovery_messages(cfg, BATTERY, 4, None).values())
        )["device"]
    )


def test_charge_allowed_template_follows_state(cfg):
    config = json.loads(
        ha.discovery_messages(cfg, BATTERY, 4, None)[
            "homeassistant/binary_sensor/bmsvision_akku1/charge_allowed/config"
        ]
    )
    cold = ha.state_payload(protocol.decode(AKKU1_COLD), NOW)
    warm = ha.state_payload(protocol.decode(make_regs(AKKU1_COLD, **{"19": 0, "1b": 0})), NOW)
    assert _render(config, cold) == "OFF"
    assert _render(config, warm) == "ON"
