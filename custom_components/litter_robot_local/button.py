"""Button platform for Litter-Robot Local."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import LitterRobotConfigEntry, new_device_signal
from .entity import LitterRobotEntity


@dataclass(frozen=True, kw_only=True)
class LitterRobotButtonDescription(ButtonEntityDescription):
    """Describes a Litter-Robot action button."""

    command: str


BUTTON_DESCRIPTIONS: tuple[LitterRobotButtonDescription, ...] = (
    LitterRobotButtonDescription(
        key="clean_cycle",
        translation_key="clean_cycle",
        icon="mdi:refresh",
        command="C",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LitterRobotConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Litter-Robot Local buttons from a config entry."""
    added_devices: set[str] = set()

    @callback
    def _async_add_device(device_id: str) -> None:
        if device_id in added_devices:
            return
        added_devices.add(device_id)
        async_add_entities(
            LitterRobotButton(entry, device_id, description)
            for description in BUTTON_DESCRIPTIONS
        )

    for device_id in list(entry.runtime_data.devices):
        _async_add_device(device_id)

    entry.async_on_unload(
        async_dispatcher_connect(
            hass, new_device_signal(entry.entry_id), _async_add_device
        )
    )


class LitterRobotButton(LitterRobotEntity, ButtonEntity):
    """Button triggering a local Litter-Robot command."""

    entity_description: LitterRobotButtonDescription

    def __init__(
        self,
        entry: LitterRobotConfigEntry,
        device_id: str,
        description: LitterRobotButtonDescription,
    ) -> None:
        """Initialize the button."""
        super().__init__(entry, device_id, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        """Handle button press."""
        await self._async_send_command(self.entity_description.command)
