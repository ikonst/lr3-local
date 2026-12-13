"""Protocol parser, checksum, frame builders, and state model for Litter-Robot UDP."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from .const import COMMANDS, DRAWER_FULL_CODES, STATUSES, UNKNOWN_STATUS, StatusInfo

CRC_SEED = 0x10E3


def crc16_ibm(data: bytes, init: int = 0x0000) -> int:
    """Compute CRC-16/IBM (reflected polynomial 0xA001)."""
    crc = init
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def lr3_checksum(payload_with_trailing_comma: bytes) -> str:
    """Compute the 8-hex-character Litter-Robot 3 dual CRC-16 checksum."""
    crc1 = crc16_ibm(payload_with_trailing_comma, init=CRC_SEED)
    hex1 = f"{crc1:04X}"
    crc2 = crc16_ibm(payload_with_trailing_comma + hex1.encode("ascii"), init=crc1)
    return f"{hex1}{crc2:04X}"


def verify_checksum(raw_data: bytes) -> bool:
    """Verify the trailing 8-hex-character LR3 checksum of a raw frame."""
    stripped = raw_data.strip()
    comma_idx = stripped.rfind(b",")
    if comma_idx == -1:
        return False
    payload = stripped[: comma_idx + 1]
    given = stripped[comma_idx + 1 :]
    if len(given) != 8:
        return False
    try:
        given_str = given.decode("ascii").upper()
    except UnicodeDecodeError:
        return False
    return lr3_checksum(payload) == given_str


def build_server_command(
    cmd: str,
    model: str,
    device_id: str,
    msg_num: int,
) -> bytes:
    """Build a signed server-to-robot UDP command frame."""
    clean_cmd = cmd.lstrip("<").strip()
    if not clean_cmd:
        raise ValueError("Command must not be empty")
    msg_num_hex = f"{msg_num & 0xFFFF:04X}"
    payload = f"<{clean_cmd},{model},{device_id},{msg_num_hex},".encode("ascii")
    return payload + lr3_checksum(payload).encode("ascii")


def build_robot_ack(
    cmd: Literal["AOK", "NOK"],
    device_id: str,
    ack_num: str,
    msg_num: str,
) -> bytes:
    """Build a signed robot-to-server AOK/NOK frame (used when rewriting ACK numbers)."""
    payload = f"{cmd},{device_id},{ack_num},{msg_num},".encode("ascii")
    return payload + lr3_checksum(payload).encode("ascii")


def build_server_ack(device_id: str, cmd: Literal["AOK", "NOK"] = "AOK") -> bytes:
    """Build a server-to-robot AOK/NOK acknowledgement frame."""
    return f"{cmd},{device_id}".encode("ascii")


def parse_hex_seq(value: str) -> int | None:
    """Parse a 16-bit hex sequence number string into an integer."""
    try:
        parsed = int(value, 16)
    except ValueError:
        return None
    if 0 <= parsed <= 0xFFFF:
        return parsed
    return None


def is_seq_newer(candidate: int, current: int) -> bool:
    """Return True if candidate is strictly newer than current in mod-65536 space."""
    diff = (candidate - current) & 0xFFFF
    return 0 < diff < 0x8000


def describe_command(cmd: str) -> str:
    """Return a human-readable description for a server-to-robot command code."""
    if cmd in COMMANDS:
        return COMMANDS[cmd]
    if cmd.startswith("S1") and len(cmd) > 2:
        return f"Turn on sleep mode ({cmd[2:]})"
    return f"Unknown command ({cmd})"


def parse_prefixed_bool(value: str, prefix: str) -> bool | None:
    """Parse a prefixed boolean field such as 'NL1'/'NL0', 'PL1'/'PL0', 'SM1'/'SM0'."""
    if value == f"{prefix}1":
        return True
    if value == f"{prefix}0":
        return False
    return None


def parse_wait_minutes(value: str) -> int | None:
    """Parse a wait-time code like 'W3' (3), 'W7' (7), 'WF' (15) into minutes."""
    if len(value) < 2 or value[0] != "W":
        return None
    try:
        return int(value[1:], 16)
    except ValueError:
        return None


@dataclass(slots=True)
class RobotStatusMessage:
    """12-field status packet sent from robot to server."""

    direction: str
    model: str
    device_id: str
    unk4: str
    power: str
    status_code: str
    wait_raw: str
    wait_minutes: int | None
    light_raw: str
    nightlight: bool | None
    sleep_mode_raw: str
    sleep_mode: bool | None
    sleep_time: str | None
    lock_raw: str
    panel_lock: bool | None
    cs_code: str
    msg_num: str
    chksum: str

    @property
    def status_info(self) -> StatusInfo:
        """Return structured metadata for the status code."""
        return STATUSES.get(self.status_code, UNKNOWN_STATUS)


@dataclass(slots=True)
class RobotYCodeMessage:
    """6-field auxiliary packet sent from robot to server."""

    direction: str
    model: str
    device_id: str
    unk4: str
    y_code: str
    msg_num: str
    chksum: str


@dataclass(slots=True)
class RobotAckMessage:
    """5-field AOK/NOK acknowledgement sent from robot to server."""

    cmd: Literal["AOK", "NOK"]
    device_id: str
    ack_num: str
    msg_num: str
    chksum: str


@dataclass(slots=True)
class ServerCommandMessage:
    """5-field command packet sent from server to robot."""

    direction: str
    cmd: str
    cmd_description: str
    model: str
    device_id: str
    msg_num: str
    chksum: str


@dataclass(slots=True)
class ServerAckMessage:
    """2-field AOK/NOK acknowledgement sent from server to robot."""

    cmd: Literal["AOK", "NOK"]
    device_id: str


ParsedRobotMessage = RobotStatusMessage | RobotYCodeMessage | RobotAckMessage
ParsedServerMessage = ServerCommandMessage | ServerAckMessage


def parse_robot_message(raw_data: bytes) -> ParsedRobotMessage | None:
    """Parse a raw UDP payload sent by the Litter-Robot."""
    try:
        msg = raw_data.strip().decode("ascii")
    except UnicodeDecodeError:
        return None

    if not msg:
        return None

    parts = msg.split(",")

    if len(parts) == 12 and len(parts[0]) >= 2:
        sleep_field = parts[7]
        sleep_mode_raw = sleep_field[:3]
        sleep_time = sleep_field[3:] or None
        return RobotStatusMessage(
            direction=parts[0][0],
            model=parts[0][1:],
            device_id=parts[1],
            unk4=parts[2],
            power=parts[3],
            status_code=parts[4],
            wait_raw=parts[5],
            wait_minutes=parse_wait_minutes(parts[5]),
            light_raw=parts[6],
            nightlight=parse_prefixed_bool(parts[6], "NL"),
            sleep_mode_raw=sleep_mode_raw,
            sleep_mode=parse_prefixed_bool(sleep_mode_raw, "SM"),
            sleep_time=sleep_time,
            lock_raw=parts[8],
            panel_lock=parse_prefixed_bool(parts[8], "PL"),
            cs_code=parts[9],
            msg_num=parts[10],
            chksum=parts[11],
        )

    if len(parts) == 6 and len(parts[0]) >= 2:
        return RobotYCodeMessage(
            direction=parts[0][0],
            model=parts[0][1:],
            device_id=parts[1],
            unk4=parts[2],
            y_code=parts[3],
            msg_num=parts[4],
            chksum=parts[5],
        )

    if len(parts) == 5 and parts[0] in ("AOK", "NOK"):
        cmd: Literal["AOK", "NOK"] = "AOK" if parts[0] == "AOK" else "NOK"
        return RobotAckMessage(
            cmd=cmd,
            device_id=parts[1],
            ack_num=parts[2],
            msg_num=parts[3],
            chksum=parts[4],
        )

    return None


def parse_server_message(raw_data: bytes) -> ParsedServerMessage | None:
    """Parse a raw UDP payload sent by the upstream server."""
    try:
        msg = raw_data.strip().decode("ascii")
    except UnicodeDecodeError:
        return None

    if not msg:
        return None

    parts = msg.split(",")

    if len(parts) == 5 and len(parts[0]) >= 2 and parts[0][0] in ("<", ">"):
        cmd = parts[0][1:]
        return ServerCommandMessage(
            direction=parts[0][0],
            cmd=cmd,
            cmd_description=describe_command(cmd),
            model=parts[1],
            device_id=parts[2],
            msg_num=parts[3],
            chksum=parts[4],
        )

    if len(parts) == 2 and parts[0] in ("AOK", "NOK"):
        ack_cmd: Literal["AOK", "NOK"] = "AOK" if parts[0] == "AOK" else "NOK"
        return ServerAckMessage(cmd=ack_cmd, device_id=parts[1])

    return None


@dataclass(slots=True)
class RobotState:
    """Latest aggregated state for a single Litter-Robot device."""

    device_id: str
    model: str | None = None
    power: str | None = None
    status_code: str | None = None
    status_key: str | None = None
    status_description: str | None = None
    error: bool | None = None
    wait_raw: str | None = None
    wait_minutes: int | None = None
    nightlight: bool | None = None
    sleep_mode: bool | None = None
    sleep_time: str | None = None
    panel_lock: bool | None = None
    cs_code: str | None = None
    y_code: str | None = None
    last_msg_num: str | None = None
    last_ack: str | None = None
    last_server_cmd: str | None = None
    last_server_cmd_description: str | None = None
    last_server_msg_num: int | None = None
    last_seen: datetime | None = None
    available: bool = True

    @property
    def power_on(self) -> bool | None:
        """Return True when unit is enabled (not soft-off)."""
        if self.status_code is None:
            return None
        return self.status_code != "OFF"

    @property
    def drawer_full(self) -> bool | None:
        """Return whether the drawer is reported as full (warning or stopped)."""
        if self.status_code is None:
            return None
        return self.status_code in DRAWER_FULL_CODES

    @property
    def bonnet_removed(self) -> bool | None:
        """Return whether the bonnet is reported as removed."""
        if self.status_code is None:
            return None
        return self.status_code == "BR"

    @property
    def ac_power(self) -> bool | None:
        """Return True when powered via AC, False when on backup power."""
        if self.power is None:
            return None
        return self.power == "AC"

    @property
    def last_server_msg_num_hex(self) -> str | None:
        """Return last known server-to-robot sequence number formatted as 4 hex chars."""
        if self.last_server_msg_num is None:
            return None
        return f"{self.last_server_msg_num & 0xFFFF:04X}"

    def apply_robot_message(
        self, message: ParsedRobotMessage, now: datetime | None = None
    ) -> None:
        """Update state in place from a parsed robot message."""
        self.last_seen = now or datetime.now(timezone.utc)
        self.available = True

        if isinstance(message, RobotStatusMessage):
            info = message.status_info
            if message.model:
                self.model = message.model
            self.power = message.power
            self.status_code = message.status_code
            self.status_key = info.key
            self.status_description = info.description
            self.error = info.error
            self.wait_raw = message.wait_raw
            self.wait_minutes = message.wait_minutes
            self.nightlight = message.nightlight
            self.sleep_mode = message.sleep_mode
            self.sleep_time = message.sleep_time
            self.panel_lock = message.panel_lock
            self.cs_code = message.cs_code
            self.last_msg_num = message.msg_num
        elif isinstance(message, RobotYCodeMessage):
            if message.model:
                self.model = message.model
            self.y_code = message.y_code
            self.last_msg_num = message.msg_num
        elif isinstance(message, RobotAckMessage):
            self.last_ack = message.cmd
            self.last_msg_num = message.msg_num

    def apply_server_message(self, message: ParsedServerMessage) -> None:
        """Update state in place from a parsed server message."""
        if isinstance(message, ServerCommandMessage):
            if message.model:
                self.model = message.model
            self.last_server_cmd = message.cmd
            self.last_server_cmd_description = message.cmd_description

    def apply_local_command_ack(self, cmd: str) -> None:
        """Optimistically update local state after the robot AOKs a local command."""
        clean_cmd = cmd.lstrip("<").strip()
        self.last_server_cmd = clean_cmd
        self.last_server_cmd_description = describe_command(clean_cmd)

        if clean_cmd == "N1":
            self.nightlight = True
        elif clean_cmd == "N0":
            self.nightlight = False
        elif clean_cmd == "L1":
            self.panel_lock = True
        elif clean_cmd == "L0":
            self.panel_lock = False
        elif clean_cmd == "S0":
            self.sleep_mode = False
            self.sleep_time = None
        elif clean_cmd.startswith("S1"):
            self.sleep_mode = True
            if len(clean_cmd) > 2:
                self.sleep_time = clean_cmd[2:]
        elif clean_cmd == "W3":
            self.wait_raw = "W3"
            self.wait_minutes = 3
        elif clean_cmd == "W7":
            self.wait_raw = "W7"
            self.wait_minutes = 7
        elif clean_cmd == "WF":
            self.wait_raw = "WF"
            self.wait_minutes = 15
        elif clean_cmd == "P0":
            self.status_code = "OFF"
            info = STATUSES["OFF"]
            self.status_key = info.key
            self.status_description = info.description
            self.error = info.error
        elif clean_cmd == "P1" and self.status_code == "OFF":
            self.status_code = "Rdy"
            info = STATUSES["Rdy"]
            self.status_key = info.key
            self.status_description = info.description
            self.error = info.error
