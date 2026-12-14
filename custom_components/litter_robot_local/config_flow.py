"""Config flow and reconfigure flow for Litter-Robot 3 Local."""

from __future__ import annotations

import ipaddress
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
)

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
    DEFAULT_LISTEN_HOST,
    DEFAULT_ROBOT_IP,
    DEFAULT_ROBOT_PORT,
    DEFAULT_SERVER_PORT,
    DEFAULT_STALE_TIMEOUT,
    DEFAULT_UPSTREAM_HOST,
    DEFAULT_UPSTREAM_PORT,
    DOMAIN,
)

PORT_VALIDATOR = vol.All(vol.Coerce(int), vol.Range(min=1, max=65535))
TIMEOUT_VALIDATOR = vol.All(vol.Coerce(int), vol.Range(min=0, max=86400))


def _is_valid_ipv4(value: str) -> bool:
    try:
        ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return True


def _validate_local_input(user_input: dict[str, Any]) -> dict[str, str]:
    """Validate local-only configuration input."""
    errors: dict[str, str] = {}

    listen_host = user_input.get(CONF_LISTEN_HOST, "").strip()
    if not listen_host or not _is_valid_ipv4(listen_host):
        errors[CONF_LISTEN_HOST] = "invalid_ip"

    robot_ip = user_input.get(CONF_ROBOT_IP, "").strip()
    if robot_ip and not _is_valid_ipv4(robot_ip):
        errors[CONF_ROBOT_IP] = "invalid_ip"

    return errors


def _validate_proxy_input(user_input: dict[str, Any]) -> dict[str, str]:
    """Validate proxy (forward to upstream) configuration input."""
    errors = _validate_local_input(user_input)

    if user_input.get(CONF_SERVER_PORT) == user_input.get(CONF_ROBOT_PORT):
        errors[CONF_ROBOT_PORT] = "same_port"

    dns_server = user_input.get(CONF_DNS_SERVER, "").strip()
    if not dns_server or not _is_valid_ipv4(dns_server):
        errors[CONF_DNS_SERVER] = "invalid_ip"

    upstream_host = user_input.get(CONF_UPSTREAM_HOST, "").strip()
    if not upstream_host:
        errors[CONF_UPSTREAM_HOST] = "missing_upstream"

    return errors


def _build_local_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_LISTEN_HOST,
                default=defaults.get(CONF_LISTEN_HOST, DEFAULT_LISTEN_HOST),
            ): str,
            vol.Required(
                CONF_SERVER_PORT,
                default=defaults.get(CONF_SERVER_PORT, DEFAULT_SERVER_PORT),
            ): PORT_VALIDATOR,
            vol.Optional(
                CONF_ROBOT_IP,
                default=defaults.get(CONF_ROBOT_IP, DEFAULT_ROBOT_IP),
            ): str,
            vol.Required(
                CONF_STALE_TIMEOUT,
                default=defaults.get(CONF_STALE_TIMEOUT, DEFAULT_STALE_TIMEOUT),
            ): TIMEOUT_VALIDATOR,
        }
    )


def _build_proxy_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_LISTEN_HOST,
                default=defaults.get(CONF_LISTEN_HOST, DEFAULT_LISTEN_HOST),
            ): str,
            vol.Required(
                CONF_SERVER_PORT,
                default=defaults.get(CONF_SERVER_PORT, DEFAULT_SERVER_PORT),
            ): PORT_VALIDATOR,
            vol.Required(
                CONF_ROBOT_PORT,
                default=defaults.get(CONF_ROBOT_PORT, DEFAULT_ROBOT_PORT),
            ): PORT_VALIDATOR,
            vol.Optional(
                CONF_ROBOT_IP,
                default=defaults.get(CONF_ROBOT_IP, DEFAULT_ROBOT_IP),
            ): str,
            vol.Required(
                CONF_UPSTREAM_HOST,
                default=defaults.get(CONF_UPSTREAM_HOST, DEFAULT_UPSTREAM_HOST),
            ): str,
            vol.Required(
                CONF_UPSTREAM_PORT,
                default=defaults.get(CONF_UPSTREAM_PORT, DEFAULT_UPSTREAM_PORT),
            ): PORT_VALIDATOR,
            vol.Required(
                CONF_DNS_SERVER,
                default=defaults.get(CONF_DNS_SERVER, DEFAULT_DNS_SERVER),
            ): str,
            vol.Required(
                CONF_STALE_TIMEOUT,
                default=defaults.get(CONF_STALE_TIMEOUT, DEFAULT_STALE_TIMEOUT),
            ): TIMEOUT_VALIDATOR,
        }
    )


class LitterRobotLocalConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle initial setup and reconfiguration for Litter-Robot 3 Local."""

    VERSION = 1

    def _current_config(self) -> dict[str, Any]:
        """Return merged current config when reconfiguring, or empty dict on setup."""
        if self.source == SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            return {**entry.data, **entry.options}
        return {}

    async def _async_finish(
        self, cleaned: dict[str, Any], *, is_local_only: bool
    ) -> ConfigFlowResult:
        """Create a new entry or update and reload an existing entry."""
        unique_id = f"{cleaned[CONF_LISTEN_HOST]}:{cleaned[CONF_SERVER_PORT]}"
        mode_label = "Local" if is_local_only else "Proxy"
        title = f"Litter-Robot 3 {mode_label} (UDP {cleaned[CONF_SERVER_PORT]})"

        if self.source == SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            if unique_id != entry.unique_id:
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured()
                self.hass.config_entries.async_update_entry(
                    entry, unique_id=unique_id
                )
            return self.async_update_reload_and_abort(
                entry,
                title=title,
                data=cleaned,
                options={},
            )

        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=title, data=cleaned)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose between local-only and upstream proxy modes on initial setup."""
        return self.async_show_menu(
            step_id="user",
            menu_options=["local_only", "proxy"],
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose mode when reconfiguring an existing entry."""
        current = self._current_config()
        current_mode = (
            "Proxy (forward to upstream)"
            if current.get(CONF_FORWARD_ENABLED, True)
            else "Local-only"
        )
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=["local_only", "proxy"],
            description_placeholders={"current_mode": current_mode},
        )

    async def async_step_local_only(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure local-only mode (no upstream forwarding, local AOK replies)."""
        errors: dict[str, str] = {}
        current = self._current_config()

        if user_input is not None:
            errors = _validate_local_input(user_input)
            if not errors:
                cleaned = {
                    CONF_LISTEN_HOST: user_input[CONF_LISTEN_HOST].strip(),
                    CONF_SERVER_PORT: int(user_input[CONF_SERVER_PORT]),
                    CONF_ROBOT_PORT: int(
                        current.get(CONF_ROBOT_PORT, DEFAULT_ROBOT_PORT)
                    ),
                    CONF_ROBOT_IP: user_input.get(CONF_ROBOT_IP, "").strip(),
                    CONF_FORWARD_ENABLED: False,
                    CONF_UPSTREAM_HOST: current.get(
                        CONF_UPSTREAM_HOST, DEFAULT_UPSTREAM_HOST
                    ),
                    CONF_UPSTREAM_PORT: int(
                        current.get(CONF_UPSTREAM_PORT, DEFAULT_UPSTREAM_PORT)
                    ),
                    CONF_DNS_SERVER: current.get(CONF_DNS_SERVER, DEFAULT_DNS_SERVER),
                    CONF_STALE_TIMEOUT: int(user_input[CONF_STALE_TIMEOUT]),
                }
                return await self._async_finish(cleaned, is_local_only=True)

        return self.async_show_form(
            step_id="local_only",
            data_schema=_build_local_schema(user_input or current),
            errors=errors,
        )

    async def async_step_proxy(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure proxy mode (forward to upstream while monitoring and controlling locally)."""
        errors: dict[str, str] = {}
        current = self._current_config()

        if user_input is not None:
            errors = _validate_proxy_input(user_input)
            if not errors:
                cleaned = {
                    CONF_LISTEN_HOST: user_input[CONF_LISTEN_HOST].strip(),
                    CONF_SERVER_PORT: int(user_input[CONF_SERVER_PORT]),
                    CONF_ROBOT_PORT: int(user_input[CONF_ROBOT_PORT]),
                    CONF_ROBOT_IP: user_input.get(CONF_ROBOT_IP, "").strip(),
                    CONF_FORWARD_ENABLED: True,
                    CONF_UPSTREAM_HOST: user_input[CONF_UPSTREAM_HOST].strip(),
                    CONF_UPSTREAM_PORT: int(user_input[CONF_UPSTREAM_PORT]),
                    CONF_DNS_SERVER: user_input[CONF_DNS_SERVER].strip(),
                    CONF_STALE_TIMEOUT: int(user_input[CONF_STALE_TIMEOUT]),
                }
                return await self._async_finish(cleaned, is_local_only=False)

        return self.async_show_form(
            step_id="proxy",
            data_schema=_build_proxy_schema(user_input or current),
            errors=errors,
        )
