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


def test_proxy_explicit_robot_ip_before_first_robot_packet() -> None:
    """Verify explicit robot_ip allows forwarding upstream packets before first robot heartbeat."""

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
            forward_enabled=True,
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

            # Robot sends status packet -> parsed and forwarded
            status = b">LR3,5c3f312af824b9,H,AC,BR,W3,NL1,SM0,PL1,CS00E3,0002,12345679\r\n"
            robot_transport.sendto(status, ("127.0.0.1", proxy.bound_server_port))
            forwarded, _ = await asyncio.wait_for(
                upstream_proto.received.get(), timeout=2.0
            )
            assert forwarded == status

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


def test_proxy_local_command_injection_ack_matching_and_nok_resync() -> None:
    """Verify local command uses robot's last_msg_num, suppresses local AOK/NOK, auto-resyncs on NOK code 6, and passes upstream untouched."""
    import pytest

    from litter_robot_local_pure.protocol import (
        ServerCommandMessage,
        build_robot_ack,
        build_server_command,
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

        proxy = LitterRobotProxy(
            listen_host="127.0.0.1",
            server_port=0,
            robot_port=0,
            robot_ip="",
            upstream_host="127.0.0.1",
            upstream_port=upstream_port,
            forward_enabled=True,
            stale_timeout=0,
        )

        try:
            await proxy.async_start()
            assert proxy.bound_server_port is not None
            assert proxy.bound_robot_port is not None

            # 1. Robot reports status with msg_num=98E1
            status_packet = (
                b">LR3,d33b2de2d4b3e0,H,AC,Rdy,W7,NL1,SM0,PL0,CS00CB,98E1,8D734CBC"
            )
            robot_transport.sendto(status_packet, ("127.0.0.1", proxy.bound_server_port))
            await asyncio.wait_for(upstream_proto.received.get(), timeout=2.0)

            # 2. Local command (<N0) automatically uses robot's last_msg_num (98E1)
            send_task = asyncio.create_task(
                proxy.async_send_command("d33b2de2d4b3e0", "N0", timeout=2.0, retries=1)
            )
            injected_frame, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            assert injected_frame == b"<N0,LR3,d33b2de2d4b3e0,98E1,604664D4"

            # Robot replies AOK with code=1, msg_num=98E1 -> resolved & NOT leaked upstream
            robot_transport.sendto(
                b"AOK,d33b2de2d4b3e0,1,98E1,5985D678",
                ("127.0.0.1", proxy.bound_server_port),
            )
            assert await send_task is True
            assert proxy.devices["d33b2de2d4b3e0"].nightlight is False

            await asyncio.sleep(0.05)
            assert upstream_proto.received.empty()

            # 3. Back-to-back local command when robot already advanced to 98E2:
            # First attempt uses 98E1 -> robot replies NOK code=6 with expected=98E2 ->
            # proxy auto-resyncs and retries with 98E2 -> robot replies AOK!
            resync_task = asyncio.create_task(
                proxy.async_send_command("d33b2de2d4b3e0", "C", timeout=2.0, retries=1)
            )
            first_frame, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            parsed_first = parse_server_message(first_frame)
            assert isinstance(parsed_first, ServerCommandMessage)
            assert parsed_first.msg_num == "98E1"

            robot_transport.sendto(
                build_robot_ack("NOK", "d33b2de2d4b3e0", "6", "98E2"),
                ("127.0.0.1", proxy.bound_server_port),
            )

            retry_frame, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            assert verify_checksum(retry_frame) is True
            parsed_retry = parse_server_message(retry_frame)
            assert isinstance(parsed_retry, ServerCommandMessage)
            assert parsed_retry.cmd == "C"
            assert parsed_retry.msg_num == "98E2"

            robot_transport.sendto(
                build_robot_ack("AOK", "d33b2de2d4b3e0", "1", "98E2"),
                ("127.0.0.1", proxy.bound_server_port),
            )
            assert await resync_task is True
            await asyncio.sleep(0.05)
            assert upstream_proto.received.empty()

            # 4. Upstream commands are forwarded completely untouched (no rewriting!)
            upstream_cmd = build_server_command("W3", "LR3", "d33b2de2d4b3e0", 0x98E3)
            upstream_transport.sendto(upstream_cmd, ("127.0.0.1", proxy.bound_robot_port))
            relayed, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            assert relayed == upstream_cmd

            # Upstream command's AOK IS forwarded to upstream untouched
            upstream_aok = build_robot_ack("AOK", "d33b2de2d4b3e0", "1", "98E3")
            robot_transport.sendto(upstream_aok, ("127.0.0.1", proxy.bound_server_port))
            forwarded_aok, _ = await asyncio.wait_for(upstream_proto.received.get(), timeout=2.0)
            assert forwarded_aok == upstream_aok

            # 5. Non-resyncable NOK (e.g. code=2) raises CommandRejectedError
            nok_task = asyncio.create_task(
                proxy.async_send_command("d33b2de2d4b3e0", "L1", timeout=2.0, retries=0)
            )
            await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            robot_transport.sendto(
                build_robot_ack("NOK", "d33b2de2d4b3e0", "2", "98E3"),
                ("127.0.0.1", proxy.bound_server_port),
            )
            with pytest.raises(CommandRejectedError):
                await nok_task

            # 6. No ACK triggers a retry with the SAME frame, then CommandTimeoutError
            timeout_task = asyncio.create_task(
                proxy.async_send_command(
                    "d33b2de2d4b3e0", "S119:45:02", timeout=0.5, retries=1
                )
            )
            try_1, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            try_2, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            assert try_1 == try_2
            assert verify_checksum(try_1) is True
            with pytest.raises(CommandTimeoutError):
                await timeout_task
        finally:
            await proxy.async_stop()
            robot_transport.close()
            upstream_transport.close()

    asyncio.run(_run())


def test_proxy_local_only_mode_single_socket_aok_and_commands() -> None:
    """In local-only mode, bind only server_port, reply AOK with CRLF, and inject commands locally."""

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
            assert proxy.bound_robot_port is None

            # 1. Status packet receives exact CRLF-terminated AOK
            status = b">LR3,d33b2de2d4b3e0,H,AC,Rdy,W7,NL1,SM0,PL0,CS00CE,98E1,BC5B20FC\r\n"
            robot_transport.sendto(status, ("127.0.0.1", proxy.bound_server_port))
            ack, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            assert ack == b"AOK,d33b2de2d4b3e0\r\n"

            # 2. Y-code packet also receives exact CRLF-terminated AOK
            y_pkt = b">LR3,d33b2de2d4b3e0,H,Y123,98E1,12345678\r\n"
            robot_transport.sendto(y_pkt, ("127.0.0.1", proxy.bound_server_port))
            ack2, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            assert ack2 == b"AOK,d33b2de2d4b3e0\r\n"

            # 3. Local command works in local-only mode and robot AOK is not re-ACKed
            send_task = asyncio.create_task(
                proxy.async_send_command("d33b2de2d4b3e0", "N0", timeout=2.0, retries=1)
            )
            cmd_frame, _ = await asyncio.wait_for(robot_proto.received.get(), timeout=2.0)
            assert cmd_frame == b"<N0,LR3,d33b2de2d4b3e0,98E1,604664D4"

            robot_transport.sendto(
                b"AOK,d33b2de2d4b3e0,1,98E1,5985D678",
                ("127.0.0.1", proxy.bound_server_port),
            )
            assert await send_task is True
            assert proxy.devices["d33b2de2d4b3e0"].nightlight is False

            # Robot's own AOK must NOT trigger another AOK from our local server
            await asyncio.sleep(0.05)
            assert robot_proto.received.empty()
        finally:
            await proxy.async_stop()
            robot_transport.close()

    asyncio.run(_run())
