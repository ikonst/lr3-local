"""The Litter-Robot Local integration."""

from __future__ import annotations

import logging
import re
from typing import TypeAlias

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant, ServiceCall
from homeassistant.exceptions import (
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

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
    SERVICE_SEND_COMMAND,
    SERVICE_SET_SLEEP_MODE,
    SIGNAL_DEVICE_UPDATED,
    SIGNAL_NEW_DEVICE,
)
from .proxy import LitterRobotCommandError, LitterRobotProxy

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SWITCH,
    Platform.SELECT,
]

STORAGE_VERSION = 1
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d):([0-5]\d)$")

LitterRobotConfigEntry: TypeAlias = ConfigEntry[LitterRobotProxy]

SEND_COMMAND_SCHEMA = vol.Schema(
    {
        vol.Optional("device_id"): str,
        vol.Required("command"): vol.All(str, vol.Length(min=1, max=32)),
        vol.Optional("msg_num"): vol.All(vol.Coerce(int), vol.Range(min=0, max=0xFFFF)),
    }
)

SET_SLEEP_MODE_SCHEMA = vol.Schema(
    {
        vol.Optional("device_id"): str,
        vol.Required("enabled"): bool,
        vol.Optional("start_time"): str,
    }
)


def new_device_signal(entry_id: str) -> str:
    """Return dispatcher signal name for newly discovered robots."""
    return f"{SIGNAL_NEW_DEVICE}_{entry_id}"


def device_updated_signal(entry_id: str, device_id: str) -> str:
    """Return dispatcher signal name for updates to a specific robot."""
    return f"{SIGNAL_DEVICE_UPDATED}_{entry_id}_{device_id}"


def _resolve_target_robot(
    hass: HomeAssistant, requested_id: str | None
) -> tuple[LitterRobotProxy, str]:
    """Resolve an optional HA device ID or Litter-Robot serial ID to (proxy, device_id)."""
    entries: list[LitterRobotConfigEntry] = hass.config_entries.async_loaded_entries(
        DOMAIN
    )
    all_robots: list[tuple[LitterRobotProxy, str]] = [
        (entry.runtime_data, dev_id)
        for entry in entries
        for dev_id in entry.runtime_data.devices
    ]

    if not requested_id:
        if len(all_robots) == 1:
            return all_robots[0]
        if not all_robots:
            raise ServiceValidationError(
                "No Litter-Robot devices have been discovered yet."
            )
        raise ServiceValidationError(
            "Multiple Litter-Robot devices exist; specify device_id."
        )

    # 1. Match directly by Litter-Robot hex serial device_id
    for proxy, dev_id in all_robots:
        if dev_id == requested_id:
            return proxy, dev_id

    # 2. Match via Home Assistant Device Registry ID (used by UI device selector)
    device_registry = dr.async_get(hass)
    device_entry = device_registry.async_get(requested_id)
    if device_entry is not None:
        for identifier_domain, identifier_value in device_entry.identifiers:
            if identifier_domain == DOMAIN:
                for proxy, dev_id in all_robots:
                    if dev_id == identifier_value:
                        return proxy, dev_id

    raise ServiceValidationError(
        f"Litter-Robot device '{requested_id}' was not found."
    )


def _async_register_services(hass: HomeAssistant) -> None:
    """Register domain-level services once for Litter-Robot Local."""
    if not hass.services.has_service(DOMAIN, SERVICE_SEND_COMMAND):

        async def _handle_send_command(call: ServiceCall) -> None:
            proxy, device_id = _resolve_target_robot(hass, call.data.get("device_id"))
            cmd = call.data["command"].strip()
            msg_num = call.data.get("msg_num")
            try:
                await proxy.async_send_command(device_id, cmd, msg_num=msg_num)
            except LitterRobotCommandError as err:
                raise HomeAssistantError(str(err)) from err

        hass.services.async_register(
            DOMAIN,
            SERVICE_SEND_COMMAND,
            _handle_send_command,
            schema=SEND_COMMAND_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SET_SLEEP_MODE):

        async def _handle_set_sleep_mode(call: ServiceCall) -> None:
            proxy, device_id = _resolve_target_robot(hass, call.data.get("device_id"))
            enabled: bool = call.data["enabled"]
            start_time: str | None = call.data.get("start_time")

            if not enabled:
                cmd = "S0"
            elif start_time:
                cleaned = start_time.strip()
                if not _TIME_RE.match(cleaned):
                    raise ServiceValidationError(
                        "start_time must be in HH:MM:SS 24-hour format (e.g. 19:45:02)."
                    )
                cmd = f"S1{cleaned}"
            else:
                cmd = "S1"

            try:
                await proxy.async_send_command(device_id, cmd)
            except LitterRobotCommandError as err:
                raise HomeAssistantError(str(err)) from err

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_SLEEP_MODE,
            _handle_set_sleep_mode,
            schema=SET_SLEEP_MODE_SCHEMA,
        )


async def async_setup_entry(
    hass: HomeAssistant, entry: LitterRobotConfigEntry
) -> bool:
    """Set up Litter-Robot Local from a config entry."""
    cfg = {**entry.data, **entry.options}

    seq_store: Store[dict[str, int]] = Store(
        hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.seq"
    )
    stored_seqs: dict[str, int] = dict(await seq_store.async_load() or {})

    def _on_new_device(device_id: str) -> None:
        if device_id in stored_seqs:
            state = proxy.devices.get(device_id)
            if state is not None and state.last_server_msg_num is None:
                state.last_server_msg_num = stored_seqs[device_id]
        async_dispatcher_send(hass, new_device_signal(entry.entry_id), device_id)

    def _on_device_updated(device_id: str) -> None:
        async_dispatcher_send(hass, device_updated_signal(entry.entry_id, device_id))

    def _on_seq_changed(device_id: str, seq: int) -> None:
        stored_seqs[device_id] = seq
        seq_store.async_delay_save(lambda: dict(stored_seqs), delay=5.0)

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
        on_seq_changed=_on_seq_changed,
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
                    last_server_msg_num=stored_seqs.get(identifier_value),
                )

    try:
        await proxy.async_start()
    except OSError as err:
        raise ConfigEntryNotReady(
            f"Unable to bind Litter-Robot UDP ports "
            f"({proxy.server_port}/{proxy.robot_port}): {err}"
        ) from err

    entry.runtime_data = proxy
    _async_register_services(hass)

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
        remaining = [
            e
            for e in hass.config_entries.async_loaded_entries(DOMAIN)
            if e.entry_id != entry.entry_id
        ]
        if not remaining:
            hass.services.async_remove(DOMAIN, SERVICE_SEND_COMMAND)
            hass.services.async_remove(DOMAIN, SERVICE_SET_SLEEP_MODE)
    return unload_ok


async def async_reload_entry(
    hass: HomeAssistant, entry: LitterRobotConfigEntry
) -> None:
    """Reload config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)
