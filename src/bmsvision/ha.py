"""Home Assistant integration over MQTT discovery.

Every battery becomes one Home Assistant device. All values of a battery are published as one
JSON document on ``<base>/<battery>/state``; each entity reads its field with a value template.
Entities are announced with retained discovery messages, so they survive Home Assistant restarts.

Availability is the combination of the app status (``<base>/status``, with a last-will so the
broker marks everything offline if the app dies) and a per-battery topic that goes offline when
the battery cannot be read.
"""

from __future__ import annotations

import asyncio
import json
import logging
import ssl
from dataclasses import dataclass
from datetime import datetime

import aiomqtt

from . import __version__
from .config import Battery, Config
from .protocol import (
    FAULT_CURRENT,
    FAULT_IMBALANCE,
    FAULT_TEMPERATURE,
    FAULT_VOLTAGE,
    BatteryState,
    Identity,
)

log = logging.getLogger(__name__)

REPO_URL = "https://github.com/eerorossi/BmsVision"

NAMES: dict[str, dict[str, str]] = {
    "fi": {
        "voltage": "Jännite",
        "current": "Virta",
        "power": "Teho",
        "soc": "Varaustaso",
        "temperature_1": "Lämpötila 1",
        "temperature_2": "Lämpötila 2",
        "temperature_3": "Lämpötila 3",
        "cell_min": "Pienin kennojännite",
        "cell_max": "Suurin kennojännite",
        "cell_delta": "Kennojen ero",
        "cell": "Kenno",
        "charge_allowed": "Lataus sallittu",
        "charging": "Lataus käynnissä",
        "discharging": "Purku käynnissä",
        "soh": "Terveys (SOH)",
        "max_charge_current": "Suurin latausvirta",
        "cycles": "Syklit",
        "design_capacity": "Suunniteltu kapasiteetti",
        "protection": "Suojaus aktiivinen",
        "fault_voltage": "Jännitevika",
        "fault_current": "Virtavika",
        "fault_temperature": "Lämpötilavika",
        "fault_imbalance": "Kennojen epätasapaino",
        "flags": "Liput (raaka)",
        "last_update": "Viimeisin päivitys",
    },
    "en": {
        "voltage": "Voltage",
        "current": "Current",
        "power": "Power",
        "soc": "State of charge",
        "temperature_1": "Temperature 1",
        "temperature_2": "Temperature 2",
        "temperature_3": "Temperature 3",
        "cell_min": "Lowest cell voltage",
        "cell_max": "Highest cell voltage",
        "cell_delta": "Cell spread",
        "cell": "Cell",
        "charge_allowed": "Charging allowed",
        "charging": "Charging",
        "discharging": "Discharging",
        "soh": "State of health",
        "max_charge_current": "Maximum charge current",
        "cycles": "Cycles",
        "design_capacity": "Designed capacity",
        "protection": "Protection active",
        "fault_voltage": "Voltage fault",
        "fault_current": "Current fault",
        "fault_temperature": "Temperature fault",
        "fault_imbalance": "Cell imbalance",
        "flags": "Raw flags",
        "last_update": "Last update",
    },
}


@dataclass(frozen=True)
class EntitySpec:
    key: str
    name: str
    component: str = "sensor"
    unit: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    precision: int | None = None
    category: str | None = None
    enabled: bool = True
    icon: str | None = None


def entity_specs(language: str, n_cells: int) -> list[EntitySpec]:
    n = NAMES[language]
    specs = [
        EntitySpec(
            "voltage",
            n["voltage"],
            unit="V",
            device_class="voltage",
            state_class="measurement",
            precision=2,
        ),
        EntitySpec(
            "current",
            n["current"],
            unit="A",
            device_class="current",
            state_class="measurement",
            precision=1,
        ),
        EntitySpec(
            "power",
            n["power"],
            unit="W",
            device_class="power",
            state_class="measurement",
            precision=0,
        ),
        EntitySpec(
            "soc",
            n["soc"],
            unit="%",
            device_class="battery",
            state_class="measurement",
            precision=0,
        ),
        EntitySpec(
            "temperature_1",
            n["temperature_1"],
            unit="°C",
            device_class="temperature",
            state_class="measurement",
            precision=0,
        ),
        EntitySpec(
            "temperature_2",
            n["temperature_2"],
            unit="°C",
            device_class="temperature",
            state_class="measurement",
            precision=0,
        ),
        # Observed to always equal temperature 2, so hidden by default.
        EntitySpec(
            "temperature_3",
            n["temperature_3"],
            unit="°C",
            device_class="temperature",
            state_class="measurement",
            precision=0,
            enabled=False,
        ),
        EntitySpec(
            "cell_min",
            n["cell_min"],
            unit="mV",
            device_class="voltage",
            state_class="measurement",
            precision=0,
        ),
        EntitySpec(
            "cell_max",
            n["cell_max"],
            unit="mV",
            device_class="voltage",
            state_class="measurement",
            precision=0,
        ),
        EntitySpec(
            "cell_delta",
            n["cell_delta"],
            unit="mV",
            device_class="voltage",
            state_class="measurement",
            precision=0,
            icon="mdi:chart-bell-curve",
        ),
        EntitySpec(
            "charge_allowed",
            n["charge_allowed"],
            component="binary_sensor",
            icon="mdi:battery-check",
        ),
        EntitySpec(
            "charging", n["charging"], component="binary_sensor", device_class="battery_charging"
        ),
        EntitySpec(
            "discharging",
            n["discharging"],
            component="binary_sensor",
            icon="mdi:battery-arrow-down",
        ),
    ]
    specs += [
        EntitySpec(
            f"cell_{i}",
            f"{n['cell']} {i}",
            unit="mV",
            device_class="voltage",
            state_class="measurement",
            precision=0,
            category="diagnostic",
        )
        for i in range(1, n_cells + 1)
    ]
    specs += [
        EntitySpec(
            "protection",
            n["protection"],
            component="binary_sensor",
            device_class="problem",
        ),
        EntitySpec(
            "soh",
            n["soh"],
            unit="%",
            state_class="measurement",
            precision=0,
            category="diagnostic",
            icon="mdi:battery-heart-variant",
        ),
        EntitySpec(
            "cycles",
            n["cycles"],
            state_class="total_increasing",
            precision=0,
            category="diagnostic",
            icon="mdi:counter",
        ),
        EntitySpec(
            "max_charge_current",
            n["max_charge_current"],
            unit="A",
            device_class="current",
            precision=1,
            category="diagnostic",
        ),
        EntitySpec(
            "design_capacity",
            n["design_capacity"],
            unit="Ah",
            precision=0,
            category="diagnostic",
            icon="mdi:battery-high",
        ),
    ]
    specs += [
        EntitySpec(
            f"fault_{name}",
            n[f"fault_{name}"],
            component="binary_sensor",
            device_class="problem",
            category="diagnostic",
        )
        for name in ("voltage", "current", "temperature", "imbalance")
    ]
    specs += [
        EntitySpec("flags", n["flags"], category="diagnostic", icon="mdi:flag"),
        EntitySpec(
            "last_update", n["last_update"], device_class="timestamp", category="diagnostic"
        ),
    ]
    return specs


def status_topic(cfg: Config) -> str:
    return f"{cfg.base_topic}/status"


def state_topic(cfg: Config, battery_id: str) -> str:
    return f"{cfg.base_topic}/{battery_id}/state"


def availability_topic(cfg: Config, battery_id: str) -> str:
    return f"{cfg.base_topic}/{battery_id}/availability"


def config_topic(cfg: Config, component: str, battery_id: str, key: str) -> str:
    return f"{cfg.discovery_prefix}/{component}/bmsvision_{battery_id}/{key}/config"


def state_payload(state: BatteryState, now: datetime) -> str:
    """JSON document with every value of one battery."""
    data: dict[str, object] = {
        "voltage": round(state.voltage, 2),
        "current": round(state.current, 1),
        "power": round(state.power, 1),
        "soc": state.soc,
        "temperature_1": state.temperatures[0],
        "temperature_2": state.temperatures[1],
        "temperature_3": state.temperatures[2],
        "cell_min": state.cell_min,
        "cell_max": state.cell_max,
        "cell_delta": state.cell_delta,
        "charge_allowed": state.charge_allowed,
        "charging": state.charging,
        "discharging": state.discharging,
        "protection": state.protection,
        "soh": state.soh,
        "cycles": state.cycles,
        "max_charge_current": round(state.max_charge_current, 1),
        "design_capacity": round(state.design_capacity, 1),
        "fault_voltage": bool(state.faults & FAULT_VOLTAGE),
        "fault_current": bool(state.faults & FAULT_CURRENT),
        "fault_temperature": bool(state.faults & FAULT_TEMPERATURE),
        "fault_imbalance": bool(state.faults & FAULT_IMBALANCE),
        "flags": state.flags_text,
        "last_update": now.isoformat(timespec="seconds"),
    }
    for i, mv in enumerate(state.cells_mv, start=1):
        data[f"cell_{i}"] = mv
    return json.dumps(data, separators=(",", ":"))


def discovery_messages(
    cfg: Config, battery: Battery, n_cells: int, identity: Identity | None
) -> dict[str, str]:
    """Retained discovery config messages (topic -> JSON) for one battery."""
    device: dict[str, object] = {
        "identifiers": [f"bmsvision_{battery.id}"],
        "name": battery.id,
        "manufacturer": cfg.manufacturer,
        "model": cfg.model,
        "connections": [["bluetooth", battery.mac.lower()]],
    }
    if identity and identity.firmware:
        device["sw_version"] = identity.firmware
    if identity and identity.model:
        device["hw_version"] = identity.model

    messages: dict[str, str] = {}
    for spec in entity_specs(cfg.language, n_cells):
        payload: dict[str, object] = {
            "name": spec.name,
            "unique_id": f"bmsvision_{battery.id}_{spec.key}",
            "has_entity_name": True,
            "state_topic": state_topic(cfg, battery.id),
            "availability": [
                {"topic": status_topic(cfg)},
                {"topic": availability_topic(cfg, battery.id)},
            ],
            "availability_mode": "all",
            "device": device,
            "origin": {"name": "BmsVision", "sw_version": __version__, "support_url": REPO_URL},
        }
        if spec.component == "binary_sensor":
            payload["value_template"] = "{{ 'ON' if value_json." + spec.key + " else 'OFF' }}"
            payload["payload_on"] = "ON"
            payload["payload_off"] = "OFF"
        else:
            payload["value_template"] = "{{ value_json." + spec.key + " }}"
        if spec.unit:
            payload["unit_of_measurement"] = spec.unit
        if spec.device_class:
            payload["device_class"] = spec.device_class
        if spec.state_class:
            payload["state_class"] = spec.state_class
        if spec.precision is not None:
            payload["suggested_display_precision"] = spec.precision
        if spec.category:
            payload["entity_category"] = spec.category
        if not spec.enabled:
            payload["enabled_by_default"] = False
        if spec.icon:
            payload["icon"] = spec.icon
        topic = config_topic(cfg, spec.component, battery.id, spec.key)
        messages[topic] = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return messages


class Publisher:
    """Keeps the MQTT connection alive and publishes retained messages.

    Messages are stored; after a reconnect, or when Home Assistant announces it restarted, all of
    them are published again, so no update is lost while the broker is unreachable.
    """

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self._messages: dict[str, tuple[str, bool]] = {}
        self._dirty: set[str] = set()
        self._wake = asyncio.Event()
        self._client: aiomqtt.Client | None = None

    # -- called by the application --

    def set_discovery(self, messages: dict[str, str]) -> None:
        for topic, payload in messages.items():
            self._put(topic, payload, retain=True)

    def publish_state(self, battery_id: str, payload: str) -> None:
        self._put(state_topic(self._cfg, battery_id), payload, retain=True)

    def set_availability(self, battery_id: str, online: bool) -> None:
        self._put(
            availability_topic(self._cfg, battery_id), "online" if online else "offline", True
        )

    async def goodbye(self) -> None:
        """Mark the app offline on a clean shutdown (a clean disconnect does not fire the will)."""
        client = self._client
        if client is None:
            return
        try:
            await asyncio.wait_for(
                client.publish(status_topic(self._cfg), "offline", qos=1, retain=True), 5
            )
        except (aiomqtt.MqttError, TimeoutError, OSError) as exc:
            log.warning("Could not publish offline status: %r", exc)

    # -- connection loop --

    async def run(self) -> None:
        backoff = 1.0
        while True:
            try:
                async with self._new_client() as client:
                    self._client = client
                    backoff = 1.0
                    await client.publish(status_topic(self._cfg), "online", qos=1, retain=True)
                    await client.subscribe(f"{self._cfg.discovery_prefix}/status", qos=1)
                    log.info(
                        "Connected to MQTT broker %s:%s", self._cfg.mqtt_host, self._cfg.mqtt_port
                    )
                    self._dirty = set(self._messages)
                    self._wake.set()
                    async with asyncio.TaskGroup() as group:
                        group.create_task(self._listen(client))
                        group.create_task(self._flush(client))
            except* (aiomqtt.MqttError, OSError) as errors:
                log.warning(
                    "MQTT connection problem: %s; retrying in %.0f s",
                    "; ".join(repr(e) for e in errors.exceptions),
                    backoff,
                )
            finally:
                self._client = None
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)

    # -- internals --

    def _put(self, topic: str, payload: str, retain: bool) -> None:
        if self._messages.get(topic) == (payload, retain) and topic not in self._dirty:
            return
        self._messages[topic] = (payload, retain)
        self._dirty.add(topic)
        self._wake.set()

    def _new_client(self) -> aiomqtt.Client:
        cfg = self._cfg
        return aiomqtt.Client(
            hostname=cfg.mqtt_host,
            port=cfg.mqtt_port,
            username=cfg.mqtt_user,
            password=cfg.mqtt_password,
            identifier="bmsvision-" + cfg.base_topic.replace("/", "-"),
            keepalive=30,
            will=aiomqtt.Will(status_topic(cfg), "offline", qos=1, retain=True),
            tls_context=ssl.create_default_context() if cfg.mqtt_tls else None,
        )

    async def _listen(self, client: aiomqtt.Client) -> None:
        ha_status = f"{self._cfg.discovery_prefix}/status"
        async for message in client.messages:
            if str(message.topic) != ha_status:
                continue
            payload = message.payload
            if isinstance(payload, bytes | bytearray):
                payload = bytes(payload).decode("utf-8", errors="ignore")
            if payload == "online":
                log.info("Home Assistant is online; publishing everything again")
                self._dirty = set(self._messages)
                self._wake.set()

    async def _flush(self, client: aiomqtt.Client) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            # Discovery configs first, so entities exist before their first state arrives.
            for topic in sorted(self._dirty, key=lambda t: (not t.endswith("/config"), t)):
                self._dirty.discard(topic)
                payload, retain = self._messages[topic]
                await client.publish(topic, payload, qos=1, retain=retain)
