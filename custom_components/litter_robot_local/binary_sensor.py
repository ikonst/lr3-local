"""Binary sensor platform for Litter-Robot Local."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import LitterRobotConfigEntry, new_device_signal
from .entity import LitterRobotEntity
from .protocol import RobotState


@dataclass(frozen=True, kw_only=True)
class LitterRobotBinarySensorDescription(BinarySensorEntityDescription):
    """Describes a Litter-Robot binary sensor entity."""

    value_fn: Callable[[RobotState], bool | None]
    icon_on: str | None = None
    icon_off: str | None = None


BINARY_SENSOR_DESCRIPTIONS: tuple[LitterRobotBinarySensorDescription, ...] = (
    LitterRobotBinarySensorDescription(
        key="nightlight",
        translation_key="nightlight",
        icon_on="mdi:lightbulb-on",
        icon_off="mdi:lightbulb-off",
        value_fn=lambda state: state.nightlight,
    ),
    LitterRobotBinarySensorDescription(
        key="panel_lock",
        translation_key="panel_lock",
        icon_on="mdi:lock",
        icon_off="mdi:lock-open-outline",
        value_fn=lambda state: state.panel_lock,
    ),
    LitterRobotBinarySensorDescription(
        key="sleep_mode",
        translation_key="sleep_mode",
        icon_on="mdi:sleep",
        icon_off="mdi:sleep-off",
        value_fn=lambda state: state.sleep_mode,
    ),
    LitterRobotBinarySensorDescription(
        key="problem",
        translation_key="problem",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda state: state.error,
    ),
    LitterRobotBinarySensorDescription(
        key="drawer_full",
        translation_key="drawer_full",
        device_class=BinarySensorDeviceClass.PROBLEM,
        icon_on="mdi:delete-alert",
        icon_off="mdi:delete-outline",
        value_fn=lambda state: state.drawer_full,
    ),
    LitterRobotBinarySensorDescription(
        key="bonnet_removed",
        translation_key="bonnet_removed",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda state: state.bonnet_removed,
    ),
    LitterRobotBinarySensorDescription(
        key="ac_power",
        translation_key="ac_power",
        device_class=BinarySensorDeviceClass.PLUG,
        value_fn=lambda state: state.ac_power,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LitterRobotConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Litter-Robot Local binary sensors from a config entry."""
    added_devices: set[str] = set()

    @callback
    def _async_add_device(device_id: str) -> None:
        if device_id in added_devices:
            return
        added_devices.add(device_id)
        async_add_entities(
            LitterRobotBinarySensor(entry, device_id, description)
            for description in BINARY_SENSOR_DESCRIPTIONS
        )

    for device_id in list(entry.runtime_data.devices):
        _async_add_device(device_id)

    entry.async_on_unload(
        async_dispatcher_connect(
            hass, new_device_signal(entry.entry_id), _async_add_device
        )
    )


class LitterRobotBinarySensor(LitterRobotEntity, BinarySensorEntity):
    """Binary sensor representing a boolean Litter-Robot state."""

    entity_description: LitterRobotBinarySensorDescription

    def __init__(
        self,
        entry: LitterRobotConfigEntry,
        device_id: str,
        description: LitterRobotBinarySensorDescription,
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(entry, device_id, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """Return True if the binary sensor is on."""
        state = self._state
        if state is None:
            return None
        return self.entity_description.value_fn(state)

    @property
    def icon(self) -> str | None:
        """Return dynamic icon based on state if defined."""
        if self.is_on is True and self.entity_description.icon_on:
            return self.entity_description.icon_on
        if self.is_on is False and self.entity_description.icon_off:
            return self.entity_description.icon_off
        return self.entity_description.icon
