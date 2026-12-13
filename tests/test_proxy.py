"""End-to-end async UDP tests for LitterRobotProxy."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import socket
import struct

from litter_robot_local_pure.proxy import LitterRobotProxy


class _RecordingUdpProtocol(asyncio.DatagramProtocol):
    """Test helper capturing received datagrams into an asyncio.Queue."""

    def __init__(self) -> None:
        self.received: asyncio.Queue[tuple[bytes, tuple[str, int]]] = asyncio.Queue()
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.received.put_nowait((data, addr))


class _SimpleDnsProtocol(asyncio.DatagramProtocol):
    """Minimal mock UDP DNS responder returning 127.0.0.1 for any A query."""

    def __init__(self) -> None:
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        tx_id = struct.unpack("!H", data[:2])[0]
        header = struct.pack("!HHHHHH", tx_id, 0x8180, 1, 1, 0, 0)
        answer = b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 300, 4) + socket.inet_aton("127.0.0.1")
        assert self.transport is not None
        self.transport.sendto(header + data[12:] + answer, addr)


def test_proxy_end_to_end_bidirectional_forwarding_and_state() -> None:
    """Verify robot -> proxy -> upstream -> proxy -> robot flow with DNS via mock 8.8.8.8."""

    async def _run() -> None:
        loop = asyncio.get_running_loop()

        dns_transport, _ = await loop.create_datagram_endpoint(
            _SimpleDnsProtocol, local_addr=("127.0.0.1", 0)
        )
        dns_port = dns_transport.get_extra_info("sockname")[1]

        upstream_transport, upstream_proto = await loop.create_datagram_endpoint(
            _RecordingUdpProtocol, local_addr=("127.0.0.1", 0)
        )
        upstream_port = upstream_transport.get_extra_info("sockname")[1]

        robot_transport, robot_proto = await loop.create_datagram_endpoint(
            _RecordingUdpProtocol, local_addr=("127.0.0.1", 0)
        )

        new_devices: list[str] = []
        updated_devices: list[str] = []

        proxy = LitterRobotProxy(
            listen_host="127.0.0.1",
            server_port=0,  # ephemeral port
            robot_port=0,  # ephemeral port
            robot_ip="",  # auto-learn from incoming robot datagram
            upstream_host="dispatch.prod.iothings.site",
            upstream_port=upstream_port,
            dns_server="127.0.0.1",
            dns_port=dns_port,
            forward_enabled=True,
            stale_timeout=300,
            on_new_device=new_devices.append,
            on_device_updated=updated_devices.append,
        )

        try:
            await proxy.async_start()
            assert proxy.bound_server_port is not None
            assert proxy.bound_robot_port is not None

            # 1. Robot sends status packet to proxy's server_port
            status_packet = (
                b">LR3,5c3f312af824b9,H,AC,Rdy,W7,NL0,SM0,PL0,CS00E3,0710,00D28BBA"
            )
            robot_transport.sendto(status_packet, ("127.0.0.1", proxy.bound_server_port))

            forwarded_data, from_addr = await asyncio.wait_for(
                upstream_proto.received.get(), timeout=2.0
            )
            assert forwarded_data == status_packet
            assert from_addr[1] == proxy.bound_robot_port
            assert new_devices == ["5c3f312af824b9"]

            state = proxy.devices["5c3f312af824b9"]
            assert state.status_key == "ready"
            assert state.nightlight is False
            assert state.wait_minutes == 7
            assert state.available is True

            # 2. Unparseable binary packet is STILL forwarded transparently (bug fix!)
            binary_packet = b"\xff\xfe\x00\x01binary-payload"
            robot_transport.sendto(binary_packet, ("127.0.0.1", proxy.bound_server_port))
            forwarded_bin, _ = await asyncio.wait_for(
                upstream_proto.received.get(), timeout=2.0
            )
            assert forwarded_bin == binary_packet

            # 3. Upstream server sends a command back to proxy's robot_port
            server_cmd = b"<C,LR3,5c3f312af824b9,0711,00D28BBB"
            upstream_transport.sendto(server_cmd, ("127.0.0.1", proxy.bound_robot_port))

            relayed_cmd, cmd_src = await asyncio.wait_for(
                robot_proto.received.get(), timeout=2.0
            )
            assert relayed_cmd == server_cmd
            assert cmd_src[1] == proxy.bound_server_port
            assert state.last_server_cmd == "C"
            assert state.last_server_cmd_description == "Start cleaning cycle"
            assert "5c3f312af824b9" in updated_devices

            # 4. Staleness watchdog marks device unavailable after timeout
            future_time = datetime.now(timezone.utc) + timedelta(seconds=301)
            proxy._check_stale_devices(now=future_time)
            assert state.available is False

            # 5. Next robot packet restores availability
            robot_transport.sendto(status_packet, ("127.0.0.1", proxy.bound_server_port))
            await asyncio.wait_for(upstream_proto.received.get(), timeout=2.0)
            assert state.available is True
        finally:
            await proxy.async_stop()
            robot_transport.close()
            upstream_transport.close()
            dns_transport.close()

    asyncio.run(_run())


def test_proxy_explicit_robot_ip_and_disabled_forwarding() -> None:
    """Verify explicit robot_ip forwarding before first robot packet, and forward_enabled=False."""

    async def _run() -> None:
        loop = asyncio.get_running_loop()

        robot_transport, robot_proto = await loop.create_datagram_endpoint(
            _RecordingUdpProtocol, local_addr=("127.0.0.1", 0)
        )
        robot_listen_port = robot_transport.get_extra_info("sockname")[1]

        upstream_transport, upstream_proto = await loop.create_datagram_endpoint(
            _RecordingUdpProtocol, local_addr=("127.0.0.1", 0)
        )
        upstream_port = upstream_transport.get_extra_info("sockname")[1]

        proxy = LitterRobotProxy(
            listen_host="127.0.0.1",
            server_port=0,
            robot_port=0,
            robot_ip="127.0.0.1",
            upstream_host="127.0.0.1",
            upstream_port=upstream_port,
            forward_enabled=False,
            stale_timeout=0,
        )

        try:
            await proxy.async_start()
            assert proxy.bound_server_port is not None
            assert proxy.bound_robot_port is not None

            # Override fallback robot_port to match our test robot's ephemeral port
            proxy.robot_port = robot_listen_port

            # Server sends packet BEFORE any robot packet has arrived
            cmd = b"<N1,LR3,5c3f312af824b9,0001,12345678"
            upstream_transport.sendto(cmd, ("127.0.0.1", proxy.bound_robot_port))
            relayed, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            assert relayed == cmd

            # Robot sends status packet with forward_enabled=False -> parsed, NOT forwarded
            status = b">LR3,5c3f312af824b9,H,AC,BR,W3,NL1,SM0,PL1,CS00E3,0002,12345679"
            robot_transport.sendto(status, ("127.0.0.1", proxy.bound_server_port))
            await asyncio.sleep(0.05)

            assert upstream_proto.received.empty()
            state = proxy.devices["5c3f312af824b9"]
            assert state.status_key == "bonnet_removed"
            assert state.bonnet_removed is True
            assert state.error is True
            assert state.nightlight is True
            assert state.panel_lock is True
            assert state.wait_minutes == 3
        finally:
            await proxy.async_stop()
            robot_transport.close()
            upstream_transport.close()

    asyncio.run(_run())


def test_proxy_drops_self_looped_packets() -> None:
    """Verify packets looping from our own robot_port back to server_port are dropped."""

    async def _run() -> None:
        proxy = LitterRobotProxy(
            listen_host="127.0.0.1",
            server_port=0,
            robot_port=0,
            upstream_host="127.0.0.1",
            upstream_port=1,  # updated after start to point at self
            forward_enabled=True,
            stale_timeout=0,
        )
        try:
            await proxy.async_start()
            assert proxy.bound_server_port is not None
            assert proxy.bound_robot_port is not None
            # Point upstream straight back at our own server_port
            proxy.upstream_port = proxy.bound_server_port

            looped_addr = ("127.0.0.1", proxy.bound_robot_port)
            assert proxy._is_looped_packet(looped_addr) is True
            proxy._handle_from_robot(
                b">LR3,5c3f312af824b9,H,AC,Rdy,W7,NL0,SM0,PL0,CS00E3,0710,00D28BBA",
                looped_addr,
            )
            # Dropped before state update
            assert "5c3f312af824b9" not in proxy.devices
        finally:
            await proxy.async_stop()

    asyncio.run(_run())


def test_proxy_local_command_injection_ack_suppression_and_upstream_seq_rewrite() -> None:
    """Verify local command injection, AOK suppression, and transparent upstream seq rewriting."""
    import pytest

    from litter_robot_local_pure.protocol import (
        RobotAckMessage,
        ServerCommandMessage,
        build_robot_ack,
        build_server_command,
        parse_robot_message,
        parse_server_message,
        verify_checksum,
    )
    from litter_robot_local_pure.proxy import (
        CommandRejectedError,
        CommandTimeoutError,
    )

    async def _run() -> None:
        loop = asyncio.get_running_loop()

        upstream_transport, upstream_proto = await loop.create_datagram_endpoint(
            _RecordingUdpProtocol, local_addr=("127.0.0.1", 0)
        )
        upstream_port = upstream_transport.get_extra_info("sockname")[1]

        robot_transport, robot_proto = await loop.create_datagram_endpoint(
            _RecordingUdpProtocol, local_addr=("127.0.0.1", 0)
        )

        seq_updates: list[tuple[str, int]] = []
        proxy = LitterRobotProxy(
            listen_host="127.0.0.1",
            server_port=0,
            robot_port=0,
            robot_ip="",
            upstream_host="127.0.0.1",
            upstream_port=upstream_port,
            forward_enabled=True,
            stale_timeout=0,
            on_seq_changed=lambda dev, seq: seq_updates.append((dev, seq)),
        )

        try:
            await proxy.async_start()
            assert proxy.bound_server_port is not None
            assert proxy.bound_robot_port is not None

            # 1. Robot registers itself via a status packet
            status_packet = (
                b">LR3,5c3f312af824b9,H,AC,Rdy,W7,NL0,SM0,PL0,CS00E3,0710,00D28BBA"
            )
            robot_transport.sendto(status_packet, ("127.0.0.1", proxy.bound_server_port))
            await asyncio.wait_for(upstream_proto.received.get(), timeout=2.0)

            # 2. Upstream sends an initial command (seq=0x0100) -> proxy learns counter=0x0100
            upstream_cmd_1 = build_server_command("N1", "LR3", "5c3f312af824b9", 0x0100)
            upstream_transport.sendto(upstream_cmd_1, ("127.0.0.1", proxy.bound_robot_port))
            relayed_1, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            assert relayed_1 == upstream_cmd_1
            assert proxy.devices["5c3f312af824b9"].last_server_msg_num == 0x0100

            # 3. Inject local command (<C) -> uses seq 0x0101, robot replies AOK, AOK NOT sent upstream
            send_task = asyncio.create_task(
                proxy.async_send_command("5c3f312af824b9", "C", timeout=2.0)
            )
            injected_frame, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            assert verify_checksum(injected_frame) is True
            parsed_injected = parse_server_message(injected_frame)
            assert isinstance(parsed_injected, ServerCommandMessage)
            assert parsed_injected.cmd == "C"
            assert parsed_injected.msg_num == "0101"

            # Robot replies AOK for 0101
            local_aok = build_robot_ack("AOK", "5c3f312af824b9", "0101", "0711")
            robot_transport.sendto(local_aok, ("127.0.0.1", proxy.bound_server_port))
            assert await send_task is True

            # Verify local AOK was NOT leaked to upstream
            await asyncio.sleep(0.05)
            assert upstream_proto.received.empty()

            # 4. Upstream now sends its next command with seq=0x0101 (stale because we already used 0101!)
            # Proxy MUST rewrite it to 0x0102 with a valid CRC, and rewrite robot's AOK back to 0x0101!
            upstream_cmd_2 = build_server_command("W3", "LR3", "5c3f312af824b9", 0x0101)
            upstream_transport.sendto(upstream_cmd_2, ("127.0.0.1", proxy.bound_robot_port))
            relayed_2, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            assert verify_checksum(relayed_2) is True
            parsed_relayed_2 = parse_server_message(relayed_2)
            assert isinstance(parsed_relayed_2, ServerCommandMessage)
            assert parsed_relayed_2.cmd == "W3"
            assert parsed_relayed_2.msg_num == "0102"

            # Robot replies AOK for 0102 -> proxy rewrites ack_num back to 0101 for upstream
            robot_aok_2 = build_robot_ack("AOK", "5c3f312af824b9", "0102", "0712")
            robot_transport.sendto(robot_aok_2, ("127.0.0.1", proxy.bound_server_port))
            upstream_aok, _ = await asyncio.wait_for(upstream_proto.received.get(), timeout=2.0)
            assert verify_checksum(upstream_aok) is True
            parsed_upstream_aok = parse_robot_message(upstream_aok)
            assert isinstance(parsed_upstream_aok, RobotAckMessage)
            assert parsed_upstream_aok.cmd == "AOK"
            assert parsed_upstream_aok.ack_num == "0101"
            assert parsed_upstream_aok.msg_num == "0712"

            # 5. Robot replying NOK raises CommandRejectedError and is not forwarded upstream
            nok_task = asyncio.create_task(
                proxy.async_send_command("5c3f312af824b9", "L1", timeout=2.0)
            )
            nok_frame, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            parsed_nok_cmd = parse_server_message(nok_frame)
            assert isinstance(parsed_nok_cmd, ServerCommandMessage)
            assert parsed_nok_cmd.msg_num == "0103"

            robot_nok = build_robot_ack("NOK", "5c3f312af824b9", "0103", "0713")
            robot_transport.sendto(robot_nok, ("127.0.0.1", proxy.bound_server_port))
            with pytest.raises(CommandRejectedError):
                await nok_task
            await asyncio.sleep(0.05)
            assert upstream_proto.received.empty()

            # 6. No ACK triggers a retry with the SAME seq, then CommandTimeoutError
            timeout_task = asyncio.create_task(
                proxy.async_send_command(
                    "5c3f312af824b9", "S119:45:02", timeout=0.5, retries=1
                )
            )
            first_try, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            second_try, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            assert first_try == second_try
            assert verify_checksum(first_try) is True
            with pytest.raises(CommandTimeoutError):
                await timeout_task

            assert ("5c3f312af824b9", 0x0104) in seq_updates
        finally:
            await proxy.async_stop()
            robot_transport.close()
            upstream_transport.close()

    asyncio.run(_run())


def test_proxy_offline_mode_sends_local_aok_to_robot() -> None:
    """When forward_enabled=False, proxy locally replies AOK,<device_id> to robot status packets."""

    async def _run() -> None:
        loop = asyncio.get_running_loop()
        robot_transport, robot_proto = await loop.create_datagram_endpoint(
            _RecordingUdpProtocol, local_addr=("127.0.0.1", 0)
        )

        proxy = LitterRobotProxy(
            listen_host="127.0.0.1",
            server_port=0,
            robot_port=0,
            forward_enabled=False,
            stale_timeout=0,
        )
        try:
            await proxy.async_start()
            assert proxy.bound_server_port is not None

            status = b">LR3,5c3f312af824b9,H,AC,Rdy,W7,NL0,SM0,PL0,CS00E3,0001,12345678"
            robot_transport.sendto(status, ("127.0.0.1", proxy.bound_server_port))

            ack, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            assert ack == b"AOK,5c3f312af824b9"
        finally:
            await proxy.async_stop()
            robot_transport.close()

    asyncio.run(_run())
