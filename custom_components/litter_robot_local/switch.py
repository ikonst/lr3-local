"""Switch platform for Litter-Robot Local."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import LitterRobotConfigEntry, new_device_signal
from .entity import LitterRobotEntity
from .protocol import RobotState


@dataclass(frozen=True, kw_only=True)
class LitterRobotSwitchDescription(SwitchEntityDescription):
    """Describes a controllable Litter-Robot toggle."""

    value_fn: Callable[[RobotState], bool | None]
    command_on: str
    command_off: str
    icon_on: str | None = None
    icon_off: str | None = None


SWITCH_DESCRIPTIONS: tuple[LitterRobotSwitchDescription, ...] = (
    LitterRobotSwitchDescription(
        key="power",
        translation_key="power",
        command_on="P1",
        command_off="P0",
        icon_on="mdi:power",
        icon_off="mdi:power-off",
        value_fn=lambda state: state.power_on,
    ),
    LitterRobotSwitchDescription(
        key="nightlight",
        translation_key="nightlight",
        command_on="N1",
        command_off="N0",
        icon_on="mdi:lightbulb-on",
        icon_off="mdi:lightbulb-off",
        value_fn=lambda state: state.nightlight,
    ),
    LitterRobotSwitchDescription(
        key="panel_lock",
        translation_key="panel_lock",
        command_on="L1",
        command_off="L0",
        icon_on="mdi:lock",
        icon_off="mdi:lock-open-outline",
        value_fn=lambda state: state.panel_lock,
    ),
    LitterRobotSwitchDescription(
        key="sleep_mode",
        translation_key="sleep_mode",
        command_on="S1",
        command_off="S0",
        icon_on="mdi:sleep",
        icon_off="mdi:sleep-off",
        value_fn=lambda state: state.sleep_mode,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LitterRobotConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Litter-Robot Local switches from a config entry."""
    added_devices: set[str] = set()

    @callback
    def _async_add_device(device_id: str) -> None:
        if device_id in added_devices:
            return
        added_devices.add(device_id)
        async_add_entities(
            LitterRobotSwitch(entry, device_id, description)
            for description in SWITCH_DESCRIPTIONS
        )

    for device_id in list(entry.runtime_data.devices):
        _async_add_device(device_id)

    entry.async_on_unload(
        async_dispatcher_connect(
            hass, new_device_signal(entry.entry_id), _async_add_device
        )
    )


class LitterRobotSwitch(LitterRobotEntity, SwitchEntity):
    """Switch representing a controllable Litter-Robot setting."""

    entity_description: LitterRobotSwitchDescription

    def __init__(
        self,
        entry: LitterRobotConfigEntry,
        device_id: str,
        description: LitterRobotSwitchDescription,
    ) -> None:
        """Initialize the switch."""
        super().__init__(entry, device_id, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """Return True if the switch is on."""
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

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the feature on."""
        await self._async_send_command(self.entity_description.command_on)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the feature off."""
        await self._async_send_command(self.entity_description.command_off)
