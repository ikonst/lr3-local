"""Config flow and options flow for Litter-Robot Local."""

from __future__ import annotations

import ipaddress
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback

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
)

PORT_VALIDATOR = vol.All(vol.Coerce(int), vol.Range(min=1, max=65535))
TIMEOUT_VALIDATOR = vol.All(vol.Coerce(int), vol.Range(min=0, max=86400))


def _is_valid_ipv4(value: str) -> bool:
    try:
        ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return True


def _validate_user_input(
    user_input: dict[str, Any],
    *,
    validate_bind: bool = True,
) -> dict[str, str]:
    """Validate config/options input and return a field->error_key mapping."""
    errors: dict[str, str] = {}

    if validate_bind:
        listen_host = user_input.get(CONF_LISTEN_HOST, "").strip()
        if not listen_host or not _is_valid_ipv4(listen_host):
            errors[CONF_LISTEN_HOST] = "invalid_ip"

        if user_input.get(CONF_SERVER_PORT) == user_input.get(CONF_ROBOT_PORT):
            errors[CONF_ROBOT_PORT] = "same_port"

    robot_ip = user_input.get(CONF_ROBOT_IP, "").strip()
    if robot_ip and not _is_valid_ipv4(robot_ip):
        errors[CONF_ROBOT_IP] = "invalid_ip"

    dns_server = user_input.get(CONF_DNS_SERVER, "").strip()
    if not dns_server or not _is_valid_ipv4(dns_server):
        errors[CONF_DNS_SERVER] = "invalid_ip"

    forward_enabled = bool(user_input.get(CONF_FORWARD_ENABLED, True))
    upstream_host = user_input.get(CONF_UPSTREAM_HOST, "").strip()
    if forward_enabled and not upstream_host:
        errors[CONF_UPSTREAM_HOST] = "missing_upstream"

    return errors


def _build_user_schema(defaults: dict[str, Any]) -> vol.Schema:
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
                CONF_FORWARD_ENABLED,
                default=defaults.get(CONF_FORWARD_ENABLED, DEFAULT_FORWARD_ENABLED),
            ): bool,
            vol.Optional(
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


def _build_options_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(
                CONF_ROBOT_IP,
                default=defaults.get(CONF_ROBOT_IP, DEFAULT_ROBOT_IP),
            ): str,
            vol.Required(
                CONF_FORWARD_ENABLED,
                default=defaults.get(CONF_FORWARD_ENABLED, DEFAULT_FORWARD_ENABLED),
            ): bool,
            vol.Optional(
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
    """Handle a config flow for Litter-Robot Local."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial configuration step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            errors = _validate_user_input(user_input, validate_bind=True)
            if not errors:
                cleaned = {
                    CONF_LISTEN_HOST: user_input[CONF_LISTEN_HOST].strip(),
                    CONF_SERVER_PORT: int(user_input[CONF_SERVER_PORT]),
                    CONF_ROBOT_PORT: int(user_input[CONF_ROBOT_PORT]),
                    CONF_ROBOT_IP: user_input.get(CONF_ROBOT_IP, "").strip(),
                    CONF_FORWARD_ENABLED: bool(user_input[CONF_FORWARD_ENABLED]),
                    CONF_UPSTREAM_HOST: user_input.get(CONF_UPSTREAM_HOST, "").strip(),
                    CONF_UPSTREAM_PORT: int(user_input[CONF_UPSTREAM_PORT]),
                    CONF_DNS_SERVER: user_input[CONF_DNS_SERVER].strip(),
                    CONF_STALE_TIMEOUT: int(user_input[CONF_STALE_TIMEOUT]),
                }
                unique_id = (
                    f"{cleaned[CONF_LISTEN_HOST]}:{cleaned[CONF_SERVER_PORT]}"
                )
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured()

                title = f"Litter-Robot Proxy (UDP {cleaned[CONF_SERVER_PORT]})"
                return self.async_create_entry(title=title, data=cleaned)

        return self.async_show_form(
            step_id="user",
            data_schema=_build_user_schema(user_input or {}),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow handler."""
        return LitterRobotLocalOptionsFlow()


class LitterRobotLocalOptionsFlow(OptionsFlow):
    """Handle options for Litter-Robot Local."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the integration options."""
        errors: dict[str, str] = {}
        current = {**self.config_entry.data, **self.config_entry.options}

        if user_input is not None:
            errors = _validate_user_input(user_input, validate_bind=False)
            if not errors:
                cleaned = {
                    CONF_ROBOT_IP: user_input.get(CONF_ROBOT_IP, "").strip(),
                    CONF_FORWARD_ENABLED: bool(user_input[CONF_FORWARD_ENABLED]),
                    CONF_UPSTREAM_HOST: user_input.get(CONF_UPSTREAM_HOST, "").strip(),
                    CONF_UPSTREAM_PORT: int(user_input[CONF_UPSTREAM_PORT]),
                    CONF_DNS_SERVER: user_input[CONF_DNS_SERVER].strip(),
                    CONF_STALE_TIMEOUT: int(user_input[CONF_STALE_TIMEOUT]),
                }
                return self.async_create_entry(title="", data=cleaned)

        return self.async_show_form(
            step_id="init",
            data_schema=_build_options_schema(user_input or current),
            errors=errors,
        )
