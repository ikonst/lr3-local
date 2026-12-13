"""Unit tests for the Litter-Robot UDP protocol parser and RobotState."""

from __future__ import annotations

from datetime import datetime, timezone

from litter_robot_local_pure.protocol import (
    RobotAckMessage,
    RobotState,
    RobotStatusMessage,
    RobotYCodeMessage,
    ServerAckMessage,
    ServerCommandMessage,
    parse_prefixed_bool,
    parse_robot_message,
    parse_server_message,
    parse_wait_minutes,
)


def test_parse_prefixed_bool_fixes_nl0_truthiness_bug() -> None:
    """NL0/PL0/SM0 must parse as False, not truthy non-empty strings."""
    assert parse_prefixed_bool("NL1", "NL") is True
    assert parse_prefixed_bool("NL0", "NL") is False
    assert parse_prefixed_bool("NL2", "NL") is None
    assert parse_prefixed_bool("PL1", "PL") is True
    assert parse_prefixed_bool("PL0", "PL") is False
    assert parse_prefixed_bool("SM1", "SM") is True
    assert parse_prefixed_bool("SM0", "SM") is False


def test_parse_wait_minutes_hex() -> None:
    assert parse_wait_minutes("W3") == 3
    assert parse_wait_minutes("W7") == 7
    assert parse_wait_minutes("WF") == 15
    assert parse_wait_minutes("W") is None
    assert parse_wait_minutes("X7") is None
    assert parse_wait_minutes("WZ") is None


def test_parse_robot_status_packet_full() -> None:
    raw = b">LR3,5c3f312af824b9,H,AC,Rdy,W7,NL0,SM123:34:01,PL1,CS00E3,0710,00D28BBA\r\n"
    msg = parse_robot_message(raw)
    assert isinstance(msg, RobotStatusMessage)
    assert msg.direction == ">"
    assert msg.model == "LR3"
    assert msg.device_id == "5c3f312af824b9"
    assert msg.power == "AC"
    assert msg.status_code == "Rdy"
    assert msg.status_info.key == "ready"
    assert msg.status_info.error is False
    assert msg.wait_minutes == 7
    assert msg.nightlight is False
    assert msg.sleep_mode is True
    assert msg.sleep_time == "23:34:01"
    assert msg.panel_lock is True
    assert msg.cs_code == "CS00E3"
    assert msg.msg_num == "0710"
    assert msg.chksum == "00D28BBA"


def test_parse_robot_status_sleep_off_and_drawer_full() -> None:
    raw = b">LR3,5c3f312af824b9,H,DC,DFS,WF,NL1,SM0,PL0,CS00E3,0711,00D28BBB"
    msg = parse_robot_message(raw)
    assert isinstance(msg, RobotStatusMessage)
    assert msg.nightlight is True
    assert msg.sleep_mode is False
    assert msg.sleep_time is None
    assert msg.panel_lock is False
    assert msg.wait_minutes == 15

    state = RobotState(device_id="5c3f312af824b9")
    state.apply_robot_message(msg)
    assert state.status_key == "drawer_full_stopped"
    assert state.error is True
    assert state.drawer_full is True
    assert state.bonnet_removed is False
    assert state.ac_power is False


def test_parse_robot_unknown_status_treated_as_error() -> None:
    raw = b">LR3,5c3f312af824b9,H,AC,XYZ,W3,NL0,SM0,PL0,CS0000,0001,DEADBEEF"
    msg = parse_robot_message(raw)
    assert isinstance(msg, RobotStatusMessage)
    assert msg.status_info.key == "unknown"
    assert msg.status_info.error is True


def test_parse_robot_y_code_and_ack_preserve_existing_status() -> None:
    state = RobotState(device_id="5c3f312af824b9")
    status_msg = parse_robot_message(
        b">LR3,5c3f312af824b9,H,AC,Rdy,W7,NL1,SM0,PL0,CS00E3,0710,00D28BBA"
    )
    assert status_msg is not None
    state.apply_robot_message(status_msg, now=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc))

    y_msg = parse_robot_message(b">LR3,5c3f312af824b9,H,Y123,0711,00D28BBB")
    assert isinstance(y_msg, RobotYCodeMessage)
    state.apply_robot_message(y_msg, now=datetime(2026, 1, 1, 12, 1, tzinfo=timezone.utc))
    assert state.y_code == "Y123"
    assert state.status_code == "Rdy"
    assert state.nightlight is True

    ack_msg = parse_robot_message(b"AOK,5c3f312af824b9,0711,0712,00D28BBC")
    assert isinstance(ack_msg, RobotAckMessage)
    state.apply_robot_message(ack_msg, now=datetime(2026, 1, 1, 12, 2, tzinfo=timezone.utc))
    assert state.last_ack == "AOK"
    assert state.last_msg_num == "0712"
    assert state.status_code == "Rdy"


def test_parse_server_command_and_ack() -> None:
    cmd = parse_server_message(b"<C,LR3,5c3f312af824b9,0713,00D28BBD")
    assert isinstance(cmd, ServerCommandMessage)
    assert cmd.cmd == "C"
    assert cmd.cmd_description == "Start cleaning cycle"
    assert cmd.device_id == "5c3f312af824b9"

    state = RobotState(device_id="5c3f312af824b9")
    state.apply_server_message(cmd)
    assert state.last_server_cmd == "C"
    assert state.last_server_cmd_description == "Start cleaning cycle"

    ack = parse_server_message(b"NOK,5c3f312af824b9")
    assert isinstance(ack, ServerAckMessage)
    assert ack.cmd == "NOK"
    assert ack.device_id == "5c3f312af824b9"


def test_parse_malformed_and_binary_packets_safely_return_none() -> None:
    assert parse_robot_message(b"") is None
    assert parse_robot_message(b"\xff\xfe\xfd") is None
    assert parse_robot_message(b",,,,,,,,,,,") is None
    assert parse_robot_message(b"junk,data") is None
    assert parse_server_message(b"") is None
    assert parse_server_message(b"\xff\xfe") is None
    assert parse_server_message(b",,,,") is None


def test_crc16_ibm_and_lr3_checksum_and_frame_builders() -> None:
    from litter_robot_local_pure.protocol import (
        CRC_SEED,
        build_robot_ack,
        build_server_command,
        crc16_ibm,
        describe_command,
        is_seq_newer,
        lr3_checksum,
        verify_checksum,
    )

    # Known reference test vector for standard CRC-16/IBM (ARC) with init=0x0000
    assert crc16_ibm(b"123456789", init=0x0000) == 0xBB3D

    # Verify lr3_checksum matches exact two-stage algorithm with SEED = 0x10E3
    payload = b"<C,LR3,5c3f312af824b9,06EB,"
    crc1 = crc16_ibm(payload, init=CRC_SEED)
    hex1 = f"{crc1:04X}"
    crc2 = crc16_ibm(payload + hex1.encode("ascii"), init=crc1)
    expected = f"{hex1}{crc2:04X}"
    assert lr3_checksum(payload) == expected

    # build_server_command produces a valid parseable frame with valid checksum
    frame = build_server_command("C", "LR3", "5c3f312af824b9", 0x06EB)
    assert frame == payload + expected.encode("ascii")
    assert verify_checksum(frame) is True
    assert verify_checksum(frame[:-1] + b"0") is False

    parsed = parse_server_message(frame)
    assert isinstance(parsed, ServerCommandMessage)
    assert parsed.cmd == "C"
    assert parsed.model == "LR3"
    assert parsed.device_id == "5c3f312af824b9"
    assert parsed.msg_num == "06EB"
    assert parsed.chksum == expected

    # Sleep mode with start time is accepted and described properly
    sleep_frame = build_server_command("S119:45:02", "LR3", "5c3f312af824b9", 0x06EC)
    assert verify_checksum(sleep_frame) is True
    sleep_parsed = parse_server_message(sleep_frame)
    assert isinstance(sleep_parsed, ServerCommandMessage)
    assert sleep_parsed.cmd == "S119:45:02"
    assert sleep_parsed.cmd_description == "Turn on sleep mode (19:45:02)"
    assert describe_command("S1") == "Turn on sleep mode"

    # build_robot_ack produces a valid checksummed AOK/NOK packet
    ack_frame = build_robot_ack("AOK", "5c3f312af824b9", "06EB", "0712")
    assert verify_checksum(ack_frame) is True
    ack_parsed = parse_robot_message(ack_frame)
    assert isinstance(ack_parsed, RobotAckMessage)
    assert ack_parsed.ack_num == "06EB"
    assert ack_parsed.msg_num == "0712"

    # Sequence wraparound comparisons
    assert is_seq_newer(2, 1) is True
    assert is_seq_newer(1, 1) is False
    assert is_seq_newer(1, 2) is False
    assert is_seq_newer(0x0001, 0xFFFF) is True
    assert is_seq_newer(0xFFFF, 0x0001) is False


def test_apply_local_command_ack_updates_state_optimistically() -> None:
    state = RobotState(device_id="5c3f312af824b9")

    state.apply_local_command_ack("N1")
    assert state.nightlight is True
    state.apply_local_command_ack("N0")
    assert state.nightlight is False

    state.apply_local_command_ack("L1")
    assert state.panel_lock is True
    state.apply_local_command_ack("L0")
    assert state.panel_lock is False

    state.apply_local_command_ack("W3")
    assert state.wait_minutes == 3
    state.apply_local_command_ack("WF")
    assert state.wait_minutes == 15

    state.apply_local_command_ack("S119:45:02")
    assert state.sleep_mode is True
    assert state.sleep_time == "19:45:02"
    state.apply_local_command_ack("S0")
    assert state.sleep_mode is False
    assert state.sleep_time is None

    state.apply_local_command_ack("P0")
    assert state.power_on is False
    assert state.status_code == "OFF"
    state.apply_local_command_ack("P1")
    assert state.power_on is True
    assert state.status_code == "Rdy"
