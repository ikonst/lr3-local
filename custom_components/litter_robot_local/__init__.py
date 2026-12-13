"""The Litter-Robot Local integration."""

from __future__ import annotations

import logging
from typing import TypeAlias

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import (
    CONF_DNS_SERVER,
    CONF_FORWARD_ENABLED,
    CONF_LISTEN_HOST,
    CONF_ROBOT_IP,
    CONF_ROBOT_PORT,
    CONF_SERVER_PORT,
    CONF_STALE_TIMEOUT,
    CONF_UPSTREAM_HOST,
    CONF_UPSTREAM_PORT,
    DEFAULT_DNS_SERVER,
    DEFAULT_FORWARD_ENABLED,
    DEFAULT_LISTEN_HOST,
    DEFAULT_ROBOT_IP,
    DEFAULT_ROBOT_PORT,
    DEFAULT_SERVER_PORT,
    DEFAULT_STALE_TIMEOUT,
    DEFAULT_UPSTREAM_HOST,
    DEFAULT_UPSTREAM_PORT,
    DOMAIN,
    SIGNAL_DEVICE_UPDATED,
    SIGNAL_NEW_DEVICE,
)
from .proxy import LitterRobotProxy

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR]

LitterRobotConfigEntry: TypeAlias = ConfigEntry[LitterRobotProxy]


def new_device_signal(entry_id: str) -> str:
    """Return dispatcher signal name for newly discovered robots."""
    return f"{SIGNAL_NEW_DEVICE}_{entry_id}"


def device_updated_signal(entry_id: str, device_id: str) -> str:
    """Return dispatcher signal name for updates to a specific robot."""
    return f"{SIGNAL_DEVICE_UPDATED}_{entry_id}_{device_id}"


async def async_setup_entry(
    hass: HomeAssistant, entry: LitterRobotConfigEntry
) -> bool:
    """Set up Litter-Robot Local from a config entry."""
    cfg = {**entry.data, **entry.options}

    def _on_new_device(device_id: str) -> None:
        async_dispatcher_send(hass, new_device_signal(entry.entry_id), device_id)

    def _on_device_updated(device_id: str) -> None:
        async_dispatcher_send(hass, device_updated_signal(entry.entry_id, device_id))

    proxy = LitterRobotProxy(
        listen_host=cfg.get(CONF_LISTEN_HOST, DEFAULT_LISTEN_HOST),
        server_port=int(cfg.get(CONF_SERVER_PORT, DEFAULT_SERVER_PORT)),
        robot_port=int(cfg.get(CONF_ROBOT_PORT, DEFAULT_ROBOT_PORT)),
        robot_ip=cfg.get(CONF_ROBOT_IP, DEFAULT_ROBOT_IP),
        upstream_host=cfg.get(CONF_UPSTREAM_HOST, DEFAULT_UPSTREAM_HOST),
        upstream_port=int(cfg.get(CONF_UPSTREAM_PORT, DEFAULT_UPSTREAM_PORT)),
        dns_server=cfg.get(CONF_DNS_SERVER, DEFAULT_DNS_SERVER),
        forward_enabled=bool(cfg.get(CONF_FORWARD_ENABLED, DEFAULT_FORWARD_ENABLED)),
        stale_timeout=int(cfg.get(CONF_STALE_TIMEOUT, DEFAULT_STALE_TIMEOUT)),
        on_new_device=_on_new_device,
        on_device_updated=_on_device_updated,
    )

    # Pre-register any robots already in HA's device registry so their entities
    # appear immediately after restart instead of waiting for the first packet.
    device_registry = dr.async_get(hass)
    for device_entry in dr.async_entries_for_config_entry(
        device_registry, entry.entry_id
    ):
        for identifier_domain, identifier_value in device_entry.identifiers:
            if identifier_domain == DOMAIN:
                proxy.register_known_device(
                    device_id=identifier_value,
                    model=device_entry.model,
                )

    try:
        await proxy.async_start()
    except OSError as err:
        raise ConfigEntryNotReady(
            f"Unable to bind Litter-Robot UDP ports "
            f"({proxy.server_port}/{proxy.robot_port}): {err}"
        ) from err

    entry.runtime_data = proxy

    async def _async_stop_on_shutdown(_event: Event) -> None:
        await proxy.async_stop()

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_stop_on_shutdown)
    )
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: LitterRobotConfigEntry
) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.async_stop()
    return unload_ok


async def async_reload_entry(
    hass: HomeAssistant, entry: LitterRobotConfigEntry
) -> None:
    """Reload config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)
