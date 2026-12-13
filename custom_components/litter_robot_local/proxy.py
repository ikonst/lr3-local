"""Async UDP proxy, local command injector, and state manager for Litter-Robot."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable, Coroutine
from datetime import datetime, timezone
import logging
from typing import Any

from .const import (
    DEFAULT_DNS_SERVER,
    DEFAULT_FORWARD_ENABLED,
    DEFAULT_LISTEN_HOST,
    DEFAULT_ROBOT_IP,
    DEFAULT_ROBOT_PORT,
    DEFAULT_SERVER_PORT,
    DEFAULT_STALE_TIMEOUT,
    DEFAULT_UPSTREAM_HOST,
    DEFAULT_UPSTREAM_PORT,
)
from .dns_resolver import AsyncExternalDnsResolver, DNS_PORT, DnsResolutionError
from .protocol import (
    RobotAckMessage,
    RobotState,
    RobotStatusMessage,
    RobotYCodeMessage,
    ServerCommandMessage,
    build_robot_ack,
    build_server_ack,
    build_server_command,
    is_seq_newer,
    parse_hex_seq,
    parse_robot_message,
    parse_server_message,
)

_LOGGER = logging.getLogger(__name__)

_MAX_TRACKED_ACKS = 64
DEFAULT_COMMAND_TIMEOUT = 3.0
DEFAULT_COMMAND_RETRIES = 1


class LitterRobotCommandError(Exception):
    """Base error raised when injecting a local command fails."""


class CommandRejectedError(LitterRobotCommandError):
    """Raised when the Litter-Robot replies NOK to a local command."""


class CommandTimeoutError(LitterRobotCommandError):
    """Raised when the Litter-Robot does not acknowledge a local command in time."""


class _UdpHandlerProtocol(asyncio.DatagramProtocol):
    """Minimal DatagramProtocol delegating received datagrams to a callback."""

    def __init__(
        self,
        name: str,
        callback: Callable[[bytes, tuple[str, int]], None],
    ) -> None:
        self._name = name
        self._callback = callback

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self._callback(data, addr)

    def error_received(self, exc: Exception) -> None:
        _LOGGER.warning("UDP error on %s socket: %s", self._name, exc)


class LitterRobotProxy:
    """Bidirectional UDP proxy that forwards, parses, and injects Litter-Robot commands.

    Socket layout mirrors the Litter-Robot 3 UDP protocol:
    - server_socket (default UDP 2001): pretends to be dispatch.prod.iothings.site:2001,
      receiving datagrams from the Litter-Robot and sending upstream/local commands back.
    - robot_socket (default UDP 2000): pretends to be the Litter-Robot (source port 2000),
      forwarding datagrams to upstream dispatch.prod.iothings.site:2001 and receiving replies.
    """

    def __init__(
        self,
        *,
        listen_host: str = DEFAULT_LISTEN_HOST,
        server_port: int = DEFAULT_SERVER_PORT,
        robot_port: int = DEFAULT_ROBOT_PORT,
        robot_ip: str = DEFAULT_ROBOT_IP,
        upstream_host: str = DEFAULT_UPSTREAM_HOST,
        upstream_port: int = DEFAULT_UPSTREAM_PORT,
        dns_server: str = DEFAULT_DNS_SERVER,
        dns_port: int = DNS_PORT,
        forward_enabled: bool = DEFAULT_FORWARD_ENABLED,
        stale_timeout: int = DEFAULT_STALE_TIMEOUT,
        on_new_device: Callable[[str], None] | None = None,
        on_device_updated: Callable[[str], None] | None = None,
        on_seq_changed: Callable[[str, int], None] | None = None,
    ) -> None:
        self.listen_host = listen_host
        self.server_port = server_port
        self.robot_port = robot_port
        self.robot_ip = robot_ip.strip()
        self.upstream_host = upstream_host.strip()
        self.upstream_port = upstream_port
        self.forward_enabled = forward_enabled
        self.stale_timeout = stale_timeout

        self._on_new_device = on_new_device
        self._on_device_updated = on_device_updated
        self._on_seq_changed = on_seq_changed

        self._resolver = AsyncExternalDnsResolver(
            dns_server=dns_server.strip() or DEFAULT_DNS_SERVER,
            dns_port=dns_port,
        )

        self._server_transport: asyncio.DatagramTransport | None = None
        self._robot_transport: asyncio.DatagramTransport | None = None
        self._devices: dict[str, RobotState] = {}
        self._robot_addrs: dict[str, tuple[str, int]] = {}
        self._last_robot_addr: tuple[str, int] | None = None
        self._started_at: datetime = datetime.now(timezone.utc)
        self._tasks: set[asyncio.Task[None]] = set()
        self._watchdog_task: asyncio.Task[None] | None = None
        self._running = False

        # Local command injection & sequence synchronization state
        self._command_locks: dict[str, asyncio.Lock] = {}
        self._pending_local_acks: dict[tuple[str, str], asyncio.Future[bool]] = {}
        self._local_ack_keys: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._rewritten_upstream_acks: OrderedDict[tuple[str, str], str] = OrderedDict()

    @property
    def devices(self) -> dict[str, RobotState]:
        """Return mapping of device_id to RobotState."""
        return self._devices

    @property
    def bound_server_port(self) -> int | None:
        """Return actual bound port for the server-side UDP socket (useful when port=0)."""
        if self._server_transport is None:
            return None
        sockname = self._server_transport.get_extra_info("sockname")
        return int(sockname[1]) if sockname else None

    @property
    def bound_robot_port(self) -> int | None:
        """Return actual bound port for the robot-side UDP socket (useful when port=0)."""
        if self._robot_transport is None:
            return None
        sockname = self._robot_transport.get_extra_info("sockname")
        return int(sockname[1]) if sockname else None

    def register_known_device(
        self,
        device_id: str,
        model: str | None = None,
        last_server_msg_num: int | None = None,
    ) -> RobotState:
        """Pre-register a previously known device without firing on_new_device."""
        if device_id not in self._devices:
            self._devices[device_id] = RobotState(
                device_id=device_id,
                model=model,
                last_server_msg_num=last_server_msg_num,
                available=True,
            )
        elif last_server_msg_num is not None:
            state = self._devices[device_id]
            if state.last_server_msg_num is None:
                state.last_server_msg_num = last_server_msg_num
        return self._devices[device_id]

    async def async_start(self) -> None:
        """Bind both UDP sockets, pre-warm upstream DNS, and start staleness watchdog."""
        if self._running:
            return

        loop = asyncio.get_running_loop()
        self._started_at = datetime.now(timezone.utc)

        server_transport, _ = await loop.create_datagram_endpoint(
            lambda: _UdpHandlerProtocol("server", self._handle_from_robot),
            local_addr=(self.listen_host, self.server_port),
        )
        try:
            robot_transport, _ = await loop.create_datagram_endpoint(
                lambda: _UdpHandlerProtocol("robot", self._handle_from_server),
                local_addr=(self.listen_host, self.robot_port),
            )
        except Exception:
            server_transport.close()
            raise

        self._server_transport = server_transport
        self._robot_transport = robot_transport
        self._running = True

        _LOGGER.info(
            "Litter-Robot proxy listening on %s:%s (from robot) and %s:%s (from upstream)",
            self.listen_host,
            self.bound_server_port,
            self.listen_host,
            self.bound_robot_port,
        )

        if self.forward_enabled and self.upstream_host:
            self._spawn_task(self._async_warm_dns())

        if self.stale_timeout > 0:
            self._watchdog_task = loop.create_task(self._async_staleness_watchdog())

    async def async_stop(self) -> None:
        """Stop background tasks, cancel pending commands, and close both UDP sockets."""
        self._running = False

        for future in list(self._pending_local_acks.values()):
            if not future.done():
                future.cancel()
        self._pending_local_acks.clear()

        if self._watchdog_task is not None:
            self._watchdog_task.cancel()
            try:
                await self._watchdog_task
            except asyncio.CancelledError:
                pass
            self._watchdog_task = None

        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()

        if self._server_transport is not None:
            self._server_transport.close()
            self._server_transport = None

        if self._robot_transport is not None:
            self._robot_transport.close()
            self._robot_transport = None

    async def async_send_command(
        self,
        device_id: str,
        cmd: str,
        *,
        msg_num: int | None = None,
        wait_for_ack: bool = True,
        timeout: float = DEFAULT_COMMAND_TIMEOUT,
        retries: int = DEFAULT_COMMAND_RETRIES,
    ) -> bool:
        """Inject a signed server-to-robot UDP command and optionally wait for AOK/NOK."""
        if not self._running or self._server_transport is None:
            raise LitterRobotCommandError("Litter-Robot UDP proxy is not running")

        state = self._devices.get(device_id)
        if state is None:
            raise LitterRobotCommandError(f"Unknown Litter-Robot device_id: {device_id}")

        target = self._get_robot_target(device_id)
        if target is None:
            raise LitterRobotCommandError(
                f"Network address for Litter-Robot {device_id} is not known yet; "
                "wait for a robot heartbeat or configure robot_ip"
            )

        lock = self._command_locks.setdefault(device_id, asyncio.Lock())
        async with lock:
            if msg_num is not None:
                seq = msg_num & 0xFFFF
                state.last_server_msg_num = seq
                self._notify_seq_changed(device_id, seq)
            else:
                seq = self._allocate_next_seq(state)

            seq_hex = f"{seq:04X}"
            model = state.model or "LR3"
            frame = build_server_command(cmd, model, device_id, seq)
            key = (device_id, seq_hex)

            self._record_local_ack_key(key)

            if not wait_for_ack:
                self._send_safe(self._server_transport, frame, target, "robot")
                _LOGGER.info(
                    "Injected local command %s to %s (%s:%s, seq=%s, no-wait)",
                    cmd,
                    device_id,
                    target[0],
                    target[1],
                    seq_hex,
                )
                return True

            loop = asyncio.get_running_loop()
            future: asyncio.Future[bool] = loop.create_future()
            self._pending_local_acks[key] = future

            attempts = max(1, retries + 1)
            per_attempt_timeout = max(0.2, timeout / attempts)

            try:
                for attempt in range(attempts):
                    if self._server_transport is None or not self._running:
                        raise LitterRobotCommandError("UDP proxy stopped while sending command")

                    self._send_safe(self._server_transport, frame, target, "robot")
                    _LOGGER.debug(
                        "Injected local command %s to %s (%s:%s, seq=%s, attempt=%d/%d)",
                        cmd,
                        device_id,
                        target[0],
                        target[1],
                        seq_hex,
                        attempt + 1,
                        attempts,
                    )

                    try:
                        accepted = await asyncio.wait_for(
                            asyncio.shield(future), timeout=per_attempt_timeout
                        )
                    except asyncio.TimeoutError:
                        continue

                    if not accepted:
                        raise CommandRejectedError(
                            f"Litter-Robot {device_id} rejected command '{cmd}' "
                            f"(seq {seq_hex}, NOK). If this is the first local command, "
                            "trigger one command from the Whisker app or pass a higher "
                            "msg_num via litter_robot_local.send_command to sync the counter."
                        )

                    state.apply_local_command_ack(cmd)
                    if self._on_device_updated is not None:
                        self._on_device_updated(device_id)
                    return True

                raise CommandTimeoutError(
                    f"Timed out waiting for ACK from Litter-Robot {device_id} "
                    f"for command '{cmd}' (seq {seq_hex})"
                )
            finally:
                self._pending_local_acks.pop(key, None)

    def _allocate_next_seq(self, state: RobotState) -> int:
        if state.last_server_msg_num is None:
            seq = 1
        else:
            seq = (state.last_server_msg_num + 1) & 0xFFFF
            if seq == 0:
                seq = 1
        state.last_server_msg_num = seq
        self._notify_seq_changed(state.device_id, seq)
        return seq

    def _notify_seq_changed(self, device_id: str, seq: int) -> None:
        if self._on_seq_changed is not None:
            self._on_seq_changed(device_id, seq)

    def _record_local_ack_key(self, key: tuple[str, str]) -> None:
        self._local_ack_keys[key] = None
        self._local_ack_keys.move_to_end(key)
        while len(self._local_ack_keys) > _MAX_TRACKED_ACKS:
            self._local_ack_keys.popitem(last=False)

    def _record_rewritten_ack(
        self, device_id: str, rewritten_seq_hex: str, original_seq_hex: str
    ) -> None:
        key = (device_id, rewritten_seq_hex.upper())
        self._rewritten_upstream_acks[key] = original_seq_hex
        self._rewritten_upstream_acks.move_to_end(key)
        while len(self._rewritten_upstream_acks) > _MAX_TRACKED_ACKS:
            self._rewritten_upstream_acks.popitem(last=False)

    def _spawn_task(self, coro: Coroutine[Any, Any, None]) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _async_warm_dns(self) -> None:
        try:
            await self._resolver.resolve(self.upstream_host)
        except DnsResolutionError as err:
            _LOGGER.warning("Initial upstream DNS resolution failed: %s", err)

    async def _async_staleness_watchdog(self) -> None:
        interval = min(60.0, max(1.0, self.stale_timeout / 4.0))
        while self._running:
            await asyncio.sleep(interval)
            self._check_stale_devices()

    def _check_stale_devices(self, now: datetime | None = None) -> None:
        if self.stale_timeout <= 0:
            return
        current = now or datetime.now(timezone.utc)
        for device_id, state in self._devices.items():
            if not state.available:
                continue
            ref = state.last_seen or self._started_at
            if (current - ref).total_seconds() > self.stale_timeout:
                _LOGGER.warning(
                    "Litter-Robot %s has not reported for >%ss; marking unavailable",
                    device_id,
                    self.stale_timeout,
                )
                state.available = False
                if self._on_device_updated is not None:
                    self._on_device_updated(device_id)

    def _get_robot_target(self, device_id: str | None = None) -> tuple[str, int] | None:
        if device_id and device_id in self._robot_addrs:
            addr = self._robot_addrs[device_id]
            if not self.robot_ip or addr[0] == self.robot_ip:
                return addr
        if self.robot_ip:
            if (
                self._last_robot_addr is not None
                and self._last_robot_addr[0] == self.robot_ip
            ):
                return self._last_robot_addr
            return (self.robot_ip, self.robot_port)
        return self._last_robot_addr

    def _is_looped_packet(self, addr: tuple[str, int]) -> bool:
        """Detect if a datagram on server_port originated from our own robot_port."""
        bound_robot_port = self.bound_robot_port
        if bound_robot_port is None or addr[1] != bound_robot_port:
            return False
        cached_ip, _ = self._resolver.get_cached_ip(self.upstream_host)
        return (
            cached_ip is not None
            and addr[0] == cached_ip
            and self.upstream_port == self.bound_server_port
        )

    def _handle_from_robot(self, raw_data: bytes, addr: tuple[str, int]) -> None:
        """Handle a UDP datagram received on server_port (from the Litter-Robot)."""
        if self._is_looped_packet(addr):
            _LOGGER.error(
                "Detected UDP forwarding loop from %s:%s; dropping packet. "
                "Check upstream_host/dns_server configuration.",
                addr[0],
                addr[1],
            )
            return

        self._last_robot_addr = addr

        parsed = None
        try:
            parsed = parse_robot_message(raw_data)
        except Exception:
            _LOGGER.exception("Unexpected error parsing robot packet from %s", addr)

        # Determine upstream forwarding action:
        # 1. Suppress AOK/NOK replies that belong to locally-injected commands.
        # 2. Rewrite ack_num back to upstream's original seq if we bumped an upstream command.
        # 3. Otherwise forward raw bytes unchanged (even if unparseable).
        forward_payload: bytes | None = raw_data
        is_local_ack = False

        if isinstance(parsed, RobotAckMessage) and parsed.device_id:
            ack_key = (parsed.device_id, parsed.ack_num.upper())
            if ack_key in self._local_ack_keys:
                is_local_ack = True
                forward_payload = None
                future = self._pending_local_acks.get(ack_key)
                if future is not None and not future.done():
                    future.set_result(parsed.cmd == "AOK")
                _LOGGER.debug(
                    "Matched local command %s from %s (ack=%s)",
                    parsed.cmd,
                    parsed.device_id,
                    parsed.ack_num,
                )
            elif ack_key in self._rewritten_upstream_acks:
                orig_ack_num = self._rewritten_upstream_acks.pop(ack_key)
                forward_payload = build_robot_ack(
                    parsed.cmd, parsed.device_id, orig_ack_num, parsed.msg_num
                )
                _LOGGER.debug(
                    "Rewrote robot %s ack_num %s -> %s for upstream",
                    parsed.cmd,
                    parsed.ack_num,
                    orig_ack_num,
                )

        if forward_payload is not None and self.forward_enabled and self.upstream_host:
            self._forward_to_upstream(forward_payload)
        elif (
            not self.forward_enabled
            and isinstance(parsed, (RobotStatusMessage, RobotYCodeMessage))
            and parsed.device_id
            and self._server_transport is not None
        ):
            # In offline/local-only mode, acknowledge robot updates locally.
            self._send_safe(
                self._server_transport,
                build_server_ack(parsed.device_id),
                addr,
                "robot",
            )

        if parsed is None or not parsed.device_id:
            _LOGGER.debug(
                "Unrecognized robot packet from %s:%s (%d bytes): %r",
                addr[0],
                addr[1],
                len(raw_data),
                raw_data,
            )
            return

        _LOGGER.debug("FROM_ROBOT %s:%s -> %s", addr[0], addr[1], raw_data.strip())
        self._robot_addrs[parsed.device_id] = addr

        is_new = parsed.device_id not in self._devices
        state = self._devices.get(parsed.device_id)
        if state is None:
            state = RobotState(device_id=parsed.device_id)
            self._devices[parsed.device_id] = state

        state.apply_robot_message(parsed)

        # Learn server sequence number from upstream AOKs as well.
        if (
            isinstance(parsed, RobotAckMessage)
            and parsed.cmd == "AOK"
            and not is_local_ack
        ):
            ack_seq = parse_hex_seq(parsed.ack_num)
            if ack_seq is not None and (
                state.last_server_msg_num is None
                or is_seq_newer(ack_seq, state.last_server_msg_num)
            ):
                state.last_server_msg_num = ack_seq
                self._notify_seq_changed(parsed.device_id, ack_seq)

        if is_new and self._on_new_device is not None:
            self._on_new_device(parsed.device_id)
        elif self._on_device_updated is not None:
            self._on_device_updated(parsed.device_id)

    def _forward_to_upstream(self, raw_data: bytes) -> None:
        if self._robot_transport is None:
            return

        cached_ip, is_fresh = self._resolver.get_cached_ip(self.upstream_host)
        if cached_ip is not None:
            self._send_safe(
                self._robot_transport,
                raw_data,
                (cached_ip, self.upstream_port),
                "upstream",
            )
            if not is_fresh and self._resolver.should_refresh(self.upstream_host):
                self._spawn_task(self._async_warm_dns())
            return

        self._spawn_task(self._async_resolve_and_forward(raw_data))

    async def _async_resolve_and_forward(self, raw_data: bytes) -> None:
        try:
            upstream_ip = await self._resolver.resolve(self.upstream_host)
        except DnsResolutionError as err:
            _LOGGER.warning("Dropping upstream packet; %s", err)
            return

        if self._robot_transport is not None and self._running:
            self._send_safe(
                self._robot_transport,
                raw_data,
                (upstream_ip, self.upstream_port),
                "upstream",
            )

    def _handle_from_server(self, raw_data: bytes, addr: tuple[str, int]) -> None:
        """Handle a UDP datagram received on robot_port (from upstream server)."""
        parsed = None
        try:
            parsed = parse_server_message(raw_data)
        except Exception:
            _LOGGER.exception("Unexpected error parsing server packet from %s", addr)

        outbound_data = raw_data
        device_id = parsed.device_id if parsed and parsed.device_id else None

        # Keep server-to-robot sequence numbers monotonically increasing even if
        # local commands were injected between upstream commands.
        if isinstance(parsed, ServerCommandMessage) and device_id:
            state = self._devices.get(device_id)
            upstream_seq = parse_hex_seq(parsed.msg_num)
            if state is not None and upstream_seq is not None:
                if state.last_server_msg_num is None or is_seq_newer(
                    upstream_seq, state.last_server_msg_num
                ):
                    state.last_server_msg_num = upstream_seq
                    self._notify_seq_changed(device_id, upstream_seq)
                else:
                    rewritten_seq = self._allocate_next_seq(state)
                    rewritten_hex = f"{rewritten_seq:04X}"
                    outbound_data = build_server_command(
                        parsed.cmd, parsed.model, device_id, rewritten_seq
                    )
                    self._record_rewritten_ack(device_id, rewritten_hex, parsed.msg_num)
                    _LOGGER.debug(
                        "Rewrote upstream command %s seq %s -> %s for %s",
                        parsed.cmd,
                        parsed.msg_num,
                        rewritten_hex,
                        device_id,
                    )

        target = self._get_robot_target(device_id)
        if target is not None and self._server_transport is not None:
            self._send_safe(self._server_transport, outbound_data, target, "robot")
        else:
            _LOGGER.warning(
                "Received upstream packet from %s:%s before robot address is known; "
                "set robot_ip in integration options or wait for robot heartbeat",
                addr[0],
                addr[1],
            )

        if parsed is None or not device_id:
            _LOGGER.debug(
                "Unrecognized upstream packet from %s:%s (%d bytes): %r",
                addr[0],
                addr[1],
                len(raw_data),
                raw_data,
            )
            return

        _LOGGER.debug("FROM_SERVER %s:%s -> %s", addr[0], addr[1], raw_data.strip())

        state = self._devices.get(device_id)
        if state is None:
            # Don't create phantom devices purely from unsolicited server packets,
            # wait for the robot itself to identify on the LAN.
            return

        state.apply_server_message(parsed)
        if self._on_device_updated is not None:
            self._on_device_updated(device_id)

    @staticmethod
    def _send_safe(
        transport: asyncio.DatagramTransport,
        data: bytes,
        target: tuple[str, int],
        label: str,
    ) -> None:
        try:
            transport.sendto(data, target)
            _LOGGER.debug(
                "TO_%s %s:%s (%d bytes)", label.upper(), target[0], target[1], len(data)
            )
        except OSError as err:
            _LOGGER.warning(
                "Failed to forward UDP packet to %s %s:%s: %s",
                label,
                target[0],
                target[1],
                err,
            )
