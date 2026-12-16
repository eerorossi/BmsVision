from __future__ import annotations

import pytest

from bmsvision.config import Battery, Config, ConfigError, parse_batteries


def test_parse_batteries():
    parsed = parse_batteries("Akku1=6c:b2:fd:84:41:b7, akku2=6C:B2:FD:84:43:6B")
    assert parsed == (
        Battery("akku1", "6C:B2:FD:84:41:B7"),
        Battery("akku2", "6C:B2:FD:84:43:6B"),
    )


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "akku1",
        "akku1=not-a-mac",
        "bad name=6C:B2:FD:84:41:B7",
        "a=6C:B2:FD:84:41:B7,a=6C:B2:FD:84:43:6B",
        "a=6C:B2:FD:84:41:B7,b=6C:B2:FD:84:41:B7",
    ],
)
def test_parse_batteries_rejects(raw):
    with pytest.raises(ConfigError):
        parse_batteries(raw)


def test_defaults():
    cfg = Config.from_env({"BATTERIES": "akku1=6C:B2:FD:84:41:B7", "MQTT_HOST": "broker"})
    assert cfg.mqtt_port == 1883
    assert cfg.poll_interval == 60
    assert cfg.discovery_prefix == "homeassistant"
    assert cfg.base_topic == "bmsvision"
    assert cfg.language == "fi"
    assert cfg.db_path is None


def test_overrides():
    cfg = Config.from_env(
        {
            "BATTERIES": "akku1=6C:B2:FD:84:41:B7",
            "MQTT_HOST": "broker",
            "MQTT_PORT": "8883",
            "MQTT_TLS": "true",
            "MQTT_USER": "u",
            "MQTT_PASSWORD": "p",
            "POLL_INTERVAL": "30",
            "LANGUAGE": "EN",
            "BASE_TOPIC": "/car/battery/",
            "DB_PATH": "/data/x.db",
            "BLE_ADAPTER": "hci1",
        }
    )
    assert (cfg.mqtt_port, cfg.mqtt_tls, cfg.mqtt_user, cfg.mqtt_password) == (8883, True, "u", "p")
    assert cfg.poll_interval == 30
    assert cfg.language == "en"
    assert cfg.base_topic == "car/battery"
    assert cfg.db_path == "/data/x.db"
    assert cfg.adapter == "hci1"


@pytest.mark.parametrize(
    "env",
    [
        {"MQTT_HOST": "broker"},  # no batteries
        {"BATTERIES": "a=6C:B2:FD:84:41:B7"},  # no broker
        {"BATTERIES": "a=6C:B2:FD:84:41:B7", "MQTT_HOST": "b", "POLL_INTERVAL": "2"},
        {"BATTERIES": "a=6C:B2:FD:84:41:B7", "MQTT_HOST": "b", "POLL_INTERVAL": "fast"},
        {"BATTERIES": "a=6C:B2:FD:84:41:B7", "MQTT_HOST": "b", "LANGUAGE": "sv"},
        {"BATTERIES": "a=6C:B2:FD:84:41:B7", "MQTT_HOST": "b", "MQTT_TLS": "maybe"},
        {"BATTERIES": "a=6C:B2:FD:84:41:B7", "MQTT_HOST": "b", "BASE_TOPIC": "bad topic#"},
    ],
)
def test_invalid_environment(env):
    with pytest.raises(ConfigError):
        Config.from_env(env)
