"""Configuration, read from environment variables."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

_MAC_RE = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")
_ID_RE = re.compile(r"^[a-z0-9_]+$")
_TOPIC_RE = re.compile(r"^[A-Za-z0-9_\-/]+$")


class ConfigError(ValueError):
    """Raised when the environment holds an invalid or missing setting."""


@dataclass(frozen=True)
class Battery:
    id: str
    mac: str


@dataclass(frozen=True)
class Config:
    batteries: tuple[Battery, ...]
    mqtt_host: str
    mqtt_port: int = 1883
    mqtt_user: str | None = None
    mqtt_password: str | None = None
    mqtt_tls: bool = False
    discovery_prefix: str = "homeassistant"
    base_topic: str = "bmsvision"
    poll_interval: float = 60.0
    connect_timeout: float = 20.0
    poll_timeout: float = 60.0
    offline_after: int = 3
    adapter: str | None = None
    language: str = "fi"
    manufacturer: str = "Vision"
    model: str = "LFP12-100SEV-BT"
    db_path: str | None = None
    db_retention_days: int = 14
    health_file: str = "/tmp/bmsvision.health"
    log_level: str = "INFO"

    @staticmethod
    def from_env(env: Mapping[str, str] | None = None) -> Config:
        return _from_env(os.environ if env is None else env)


def parse_batteries(raw: str) -> tuple[Battery, ...]:
    """Parse ``name=MAC,name2=MAC2`` into batteries."""
    items = [part.strip() for part in raw.split(",") if part.strip()]
    if not items:
        raise ConfigError("BATTERIES is empty. Example: BATTERIES=akku1=6C:B2:FD:84:41:B7")
    batteries: list[Battery] = []
    ids: set[str] = set()
    macs: set[str] = set()
    for item in items:
        if "=" not in item:
            raise ConfigError(f"BATTERIES entry {item!r} must look like name=AA:BB:CC:DD:EE:FF")
        name, mac = (s.strip() for s in item.split("=", 1))
        bid, mac = name.lower(), mac.upper()
        if not _ID_RE.match(bid):
            raise ConfigError(f"Battery name {name!r} may only contain letters, digits and _")
        if not _MAC_RE.match(mac):
            raise ConfigError(f"Invalid Bluetooth address {mac!r} for battery {name!r}")
        if bid in ids or mac in macs:
            raise ConfigError(f"Duplicate battery name or address: {item!r}")
        ids.add(bid)
        macs.add(mac)
        batteries.append(Battery(bid, mac))
    return tuple(batteries)


def _get(env: Mapping[str, str], key: str, default: str | None = None) -> str | None:
    value = env.get(key)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def _number(
    env: Mapping[str, str], key: str, default: float, cast: Callable[[str], float], minimum: float
) -> float:
    raw = _get(env, key)
    if raw is None:
        return default
    try:
        value = cast(raw)
    except ValueError:
        raise ConfigError(f"{key} must be a number, got {raw!r}") from None
    if value < minimum:
        raise ConfigError(f"{key} must be at least {minimum}, got {value}")
    return value


def _bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = _get(env, key)
    if raw is None:
        return default
    if raw.lower() in {"1", "true", "yes", "on"}:
        return True
    if raw.lower() in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{key} must be true or false, got {raw!r}")


def _from_env(env: Mapping[str, str]) -> Config:
    batteries_raw = _get(env, "BATTERIES")
    if batteries_raw is None:
        raise ConfigError("BATTERIES is required. Example: BATTERIES=akku1=6C:B2:FD:84:41:B7")
    host = _get(env, "MQTT_HOST")
    if host is None:
        raise ConfigError("MQTT_HOST is required (address of your MQTT broker)")

    language = (_get(env, "LANGUAGE", "fi") or "fi").lower()
    if language not in {"fi", "en"}:
        raise ConfigError(f"LANGUAGE must be fi or en, got {language!r}")

    base_topic = (_get(env, "BASE_TOPIC", "bmsvision") or "bmsvision").strip("/")
    prefix = (_get(env, "HA_DISCOVERY_PREFIX", "homeassistant") or "homeassistant").strip("/")
    for key, value in (("BASE_TOPIC", base_topic), ("HA_DISCOVERY_PREFIX", prefix)):
        if not _TOPIC_RE.match(value):
            raise ConfigError(f"{key} contains characters not allowed in a topic: {value!r}")

    log_level = (_get(env, "LOG_LEVEL", "INFO") or "INFO").upper()
    if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
        raise ConfigError(f"LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR, got {log_level!r}")

    return Config(
        batteries=parse_batteries(batteries_raw),
        mqtt_host=host,
        mqtt_port=int(_number(env, "MQTT_PORT", 1883, int, 1)),
        mqtt_user=_get(env, "MQTT_USER"),
        mqtt_password=_get(env, "MQTT_PASSWORD"),
        mqtt_tls=_bool(env, "MQTT_TLS", False),
        discovery_prefix=prefix,
        base_topic=base_topic,
        poll_interval=_number(env, "POLL_INTERVAL", 60.0, float, 10.0),
        connect_timeout=_number(env, "CONNECT_TIMEOUT", 20.0, float, 5.0),
        poll_timeout=_number(env, "POLL_TIMEOUT", 60.0, float, 10.0),
        offline_after=int(_number(env, "OFFLINE_AFTER_FAILURES", 3, int, 1)),
        adapter=_get(env, "BLE_ADAPTER"),
        language=language,
        manufacturer=_get(env, "MANUFACTURER", "Vision") or "Vision",
        model=_get(env, "MODEL", "LFP12-100SEV-BT") or "LFP12-100SEV-BT",
        db_path=_get(env, "DB_PATH"),
        db_retention_days=int(_number(env, "DB_RETENTION_DAYS", 14, int, 1)),
        health_file=_get(env, "HEALTH_FILE", "/tmp/bmsvision.health") or "/tmp/bmsvision.health",
        log_level=log_level,
    )
