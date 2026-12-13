"""Select platform for Litter-Robot Local."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import LitterRobotConfigEntry, new_device_signal
from .const import WAIT_TIME_OPTIONS, WAIT_TIME_TO_COMMAND
from .entity import LitterRobotEntity

WAIT_TIME_DESCRIPTION = SelectEntityDescription(
    key="wait_time",
    translation_key="wait_time",
    icon="mdi:timer-outline",
    options=WAIT_TIME_OPTIONS,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LitterRobotConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Litter-Robot Local select entities from a config entry."""
    added_devices: set[str] = set()

    @callback
    def _async_add_device(device_id: str) -> None:
        if device_id in added_devices:
            return
        added_devices.add(device_id)
        async_add_entities([LitterRobotWaitTimeSelect(entry, device_id)])

    for device_id in list(entry.runtime_data.devices):
        _async_add_device(device_id)

    entry.async_on_unload(
        async_dispatcher_connect(
            hass, new_device_signal(entry.entry_id), _async_add_device
        )
    )


class LitterRobotWaitTimeSelect(LitterRobotEntity, SelectEntity):
    """Select entity for configuring the clean cycle wait time (3, 7, or 15 min)."""

    entity_description = WAIT_TIME_DESCRIPTION

    def __init__(self, entry: LitterRobotConfigEntry, device_id: str) -> None:
        """Initialize the wait time selector."""
        super().__init__(entry, device_id, WAIT_TIME_DESCRIPTION.key)

    @property
    def current_option(self) -> str | None:
        """Return the currently configured wait time option."""
        state = self._state
        if state is None or state.wait_minutes is None:
            return None
        candidate = str(state.wait_minutes)
        return candidate if candidate in WAIT_TIME_TO_COMMAND else None

    async def async_select_option(self, option: str) -> None:
        """Send the wait-time command corresponding to the selected option."""
        command = WAIT_TIME_TO_COMMAND.get(option)
        if command is None:
            raise HomeAssistantError(f"Unsupported wait time option: {option}")
        await self._async_send_command(command)
