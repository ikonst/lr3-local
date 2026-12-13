"""Base entity for Litter-Robot Local."""

from __future__ import annotations

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from . import LitterRobotConfigEntry, device_updated_signal
from .const import DOMAIN
from .protocol import RobotState
from .proxy import LitterRobotCommandError


class LitterRobotEntity(Entity):
    """Shared base entity for Litter-Robot platforms."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        entry: LitterRobotConfigEntry,
        device_id: str,
        key: str,
    ) -> None:
        """Initialize the entity."""
        self._entry = entry
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}_{key}"

    @property
    def _state(self) -> RobotState | None:
        return self._entry.runtime_data.devices.get(self._device_id)

    @property
    def available(self) -> bool:
        """Return True if the robot has reported recently."""
        state = self._state
        return state is not None and state.available

    @property
    def device_info(self) -> DeviceInfo:
        """Return device metadata grouping all entities for this robot."""
        state = self._state
        model = state.model if state and state.model else "Litter-Robot"
        suffix = self._device_id[-4:].upper()
        return DeviceInfo(
            identifiers={(DOMAIN, self._device_id)},
            manufacturer="Whisker",
            model=model,
            name=f"Litter-Robot {suffix}",
            serial_number=self._device_id,
        )

    async def _async_send_command(self, cmd: str) -> None:
        """Send a signed local command to this robot, surfacing errors to HA."""
        try:
            await self._entry.runtime_data.async_send_command(self._device_id, cmd)
        except LitterRobotCommandError as err:
            raise HomeAssistantError(str(err)) from err

    async def async_added_to_hass(self) -> None:
        """Subscribe to state updates for this robot."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                device_updated_signal(self._entry.entry_id, self._device_id),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()
