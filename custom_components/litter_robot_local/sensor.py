"""Sensor platform for Litter-Robot Local."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import LitterRobotConfigEntry, new_device_signal
from .const import STATUS_OPTIONS
from .entity import LitterRobotEntity
from .protocol import RobotState


@dataclass(frozen=True, kw_only=True)
class LitterRobotSensorDescription(SensorEntityDescription):
    """Describes a Litter-Robot sensor entity."""

    value_fn: Callable[[RobotState], str | int | datetime | None]
    attrs_fn: Callable[[RobotState], dict[str, Any]] | None = None


SENSOR_DESCRIPTIONS: tuple[LitterRobotSensorDescription, ...] = (
    LitterRobotSensorDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=STATUS_OPTIONS,
        icon="mdi:cat",
        value_fn=lambda state: state.status_key,
        attrs_fn=lambda state: {
            "status_code": state.status_code,
            "description": state.status_description,
            "last_msg_num": state.last_msg_num,
        },
    ),
    LitterRobotSensorDescription(
        key="status_code",
        translation_key="status_code",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:code-tags",
        value_fn=lambda state: state.status_code,
    ),
    LitterRobotSensorDescription(
        key="power",
        translation_key="power",
        icon="mdi:power-plug",
        value_fn=lambda state: state.power,
    ),
    LitterRobotSensorDescription(
        key="wait_time",
        translation_key="wait_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        icon="mdi:timer-outline",
        value_fn=lambda state: state.wait_minutes,
        attrs_fn=lambda state: {"raw": state.wait_raw} if state.wait_raw else {},
    ),
    LitterRobotSensorDescription(
        key="sleep_time",
        translation_key="sleep_time",
        icon="mdi:clock-outline",
        value_fn=lambda state: state.sleep_time,
    ),
    LitterRobotSensorDescription(
        key="last_server_command",
        translation_key="last_server_command",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:console-network",
        value_fn=lambda state: state.last_server_cmd_description,
        attrs_fn=lambda state: (
            {"command_code": state.last_server_cmd} if state.last_server_cmd else {}
        ),
    ),
    LitterRobotSensorDescription(
        key="last_seen",
        translation_key="last_seen",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state: state.last_seen,
    ),
    LitterRobotSensorDescription(
        key="cs_code",
        translation_key="cs_code",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:identifier",
        value_fn=lambda state: state.cs_code,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LitterRobotConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Litter-Robot Local sensors from a config entry."""
    added_devices: set[str] = set()

    @callback
    def _async_add_device(device_id: str) -> None:
        if device_id in added_devices:
            return
        added_devices.add(device_id)
        async_add_entities(
            LitterRobotSensor(entry, device_id, description)
            for description in SENSOR_DESCRIPTIONS
        )

    for device_id in list(entry.runtime_data.devices):
        _async_add_device(device_id)

    entry.async_on_unload(
        async_dispatcher_connect(
            hass, new_device_signal(entry.entry_id), _async_add_device
        )
    )


class LitterRobotSensor(LitterRobotEntity, SensorEntity):
    """Sensor representing a parsed Litter-Robot field."""

    entity_description: LitterRobotSensorDescription

    def __init__(
        self,
        entry: LitterRobotConfigEntry,
        device_id: str,
        description: LitterRobotSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(entry, device_id, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> str | int | datetime | None:
        """Return the current sensor value."""
        state = self._state
        if state is None:
            return None
        return self.entity_description.value_fn(state)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return optional extra state attributes."""
        state = self._state
        if state is None or self.entity_description.attrs_fn is None:
            return None
        attrs = self.entity_description.attrs_fn(state)
        return {k: v for k, v in attrs.items() if v is not None} or None
