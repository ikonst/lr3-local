"""Constants for the Litter-Robot Local integration."""

from __future__ import annotations

from dataclasses import dataclass

DOMAIN = "litter_robot_local"

CONF_LISTEN_HOST = "listen_host"
CONF_SERVER_PORT = "server_port"
CONF_ROBOT_PORT = "robot_port"
CONF_ROBOT_IP = "robot_ip"
CONF_UPSTREAM_HOST = "upstream_host"
CONF_UPSTREAM_PORT = "upstream_port"
CONF_DNS_SERVER = "dns_server"
CONF_FORWARD_ENABLED = "forward_enabled"
CONF_STALE_TIMEOUT = "stale_timeout"

DEFAULT_LISTEN_HOST = "0.0.0.0"
DEFAULT_SERVER_PORT = 2001
DEFAULT_ROBOT_PORT = 2000
DEFAULT_ROBOT_IP = ""
DEFAULT_UPSTREAM_HOST = "dispatch.prod.iothings.site"
DEFAULT_UPSTREAM_PORT = 2001
DEFAULT_DNS_SERVER = "8.8.8.8"
DEFAULT_FORWARD_ENABLED = True
DEFAULT_STALE_TIMEOUT = 900  # 15 minutes

SIGNAL_NEW_DEVICE = f"{DOMAIN}_new_device"
SIGNAL_DEVICE_UPDATED = f"{DOMAIN}_device_updated"


@dataclass(frozen=True, slots=True)
class StatusInfo:
    """Metadata for a Litter-Robot status code."""

    key: str
    error: bool
    description: str


STATUSES: dict[str, StatusInfo] = {
    "CCC": StatusInfo("cycle_complete", False, "Cycle complete"),
    "CCP": StatusInfo("cycle_in_process", False, "Cycle in process"),
    "CSF": StatusInfo("cat_sensor_fault", True, "Cat sensor fault"),
    "SCF": StatusInfo(
        "started_with_cat_sensor_fault", True, "Started with cat sensor fault"
    ),
    "CSI": StatusInfo("cat_sensor_interrupted", False, "Cat sensor interrupted"),
    "CST": StatusInfo("cat_sensor_triggered", False, "Cat sensor triggered"),
    "DF1": StatusInfo("drawer_full_warning_1", False, "Drawer full - warning 1"),
    "DF2": StatusInfo("drawer_full_warning_2", False, "Drawer full - warning 2"),
    "DFS": StatusInfo("drawer_full_stopped", True, "Drawer full - stopped"),
    "SDF": StatusInfo("started_with_drawer_full", True, "Started with drawer full"),
    "BR": StatusInfo("bonnet_removed", True, "Bonnet removed - unit stopped"),
    "P": StatusInfo("paused", True, "Unit paused"),
    "OFF": StatusInfo("off", True, "Unit is disabled (soft off)"),
    "Rdy": StatusInfo("ready", False, "Unit is ready and ok"),
}

UNKNOWN_STATUS = StatusInfo("unknown", True, "Unknown status code")

STATUS_OPTIONS: list[str] = [info.key for info in STATUSES.values()] + [
    UNKNOWN_STATUS.key
]

DRAWER_FULL_CODES: frozenset[str] = frozenset({"DF1", "DF2", "DFS", "SDF"})

COMMANDS: dict[str, str] = {
    "C": "Start cleaning cycle",
    "W3": "Set wait time 3 minutes",
    "W7": "Set wait time 7 minutes",
    "WF": "Set wait time 15 minutes",
    "P0": "Set power off (soft off)",
    "P1": "Set power on",
    "N0": "Turn nightlight off",
    "N1": "Turn nightlight on",
    "S0": "Turn off sleep mode",
    "S1": "Turn on sleep mode",
    "L0": "Turn off panel lock",
    "L1": "Turn on panel lock",
}

WAIT_TIME_TO_COMMAND: dict[str, str] = {
    "3": "W3",
    "7": "W7",
    "15": "WF",
}

WAIT_TIME_OPTIONS: list[str] = list(WAIT_TIME_TO_COMMAND)

SERVICE_SEND_COMMAND = "send_command"
SERVICE_SET_SLEEP_MODE = "set_sleep_mode"

