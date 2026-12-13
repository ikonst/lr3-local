"""Minimal async UDP DNS A-record resolver targeting a specific DNS server.

Used so the proxy can resolve upstream hostnames (e.g. dispatch.prod.iothings.site)
against an external resolver like 8.8.8.8 without being affected by a local DNS
rewrite pointing that hostname to Home Assistant.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import secrets
import socket
import struct
import time

_LOGGER = logging.getLogger(__name__)

DNS_PORT = 53
DNS_TYPE_A = 1
DNS_CLASS_IN = 1

MIN_TTL = 60.0
MAX_TTL = 3600.0
FAILURE_RETRY_DELAY = 30.0
DEFAULT_QUERY_TIMEOUT = 5.0


class DnsResolutionError(Exception):
    """Raised when a hostname cannot be resolved via UDP DNS."""


def build_a_query(hostname: str, tx_id: int) -> bytes:
    """Build an RFC 1035 DNS A-record query packet."""
    labels = hostname.rstrip(".").split(".")
    if not labels or any(not label or len(label) > 63 for label in labels):
        raise DnsResolutionError(f"Invalid hostname: {hostname!r}")

    # Header: ID, Flags (RD=1 -> 0x0100), QDCOUNT=1, ANCOUNT=0, NSCOUNT=0, ARCOUNT=0
    header = struct.pack("!HHHHHH", tx_id, 0x0100, 1, 0, 0, 0)
    qname = b"".join(
        bytes([len(encoded)]) + encoded
        for encoded in (label.encode("ascii") for label in labels)
    ) + b"\x00"
    question = struct.pack("!HH", DNS_TYPE_A, DNS_CLASS_IN)
    return header + qname + question


def _skip_dns_name(packet: bytes, offset: int) -> int:
    """Advance offset past a DNS name (handling RFC 1035 compression pointers)."""
    length = len(packet)
    visited = 0
    while offset < length:
        byte = packet[offset]
        if byte == 0:
            return offset + 1
        if (byte & 0xC0) == 0xC0:
            if offset + 2 > length:
                raise DnsResolutionError("Truncated DNS compression pointer")
            return offset + 2
        if (byte & 0xC0) != 0:
            raise DnsResolutionError(f"Unsupported DNS label flags: {byte:#x}")
        offset += 1 + byte
        visited += 1
        if visited > 128 or offset > length:
            raise DnsResolutionError("Malformed DNS name in response")
    raise DnsResolutionError("Unexpected end of DNS packet while parsing name")


def parse_a_response(packet: bytes, expected_tx_id: int) -> tuple[str, int]:
    """Parse an RFC 1035 DNS response and return the first (ipv4, ttl)."""
    if len(packet) < 12:
        raise DnsResolutionError("DNS response shorter than 12-byte header")

    tx_id, flags, qdcount, ancount, _nscount, _arcount = struct.unpack(
        "!HHHHHH", packet[:12]
    )
    if tx_id != expected_tx_id:
        raise DnsResolutionError(
            f"DNS transaction ID mismatch: expected {expected_tx_id:#x}, got {tx_id:#x}"
        )

    is_response = bool(flags & 0x8000)
    rcode = flags & 0x000F
    if not is_response:
        raise DnsResolutionError("Received DNS query instead of response")
    if rcode != 0:
        raise DnsResolutionError(f"DNS server returned error RCODE={rcode}")

    offset = 12
    for _ in range(qdcount):
        offset = _skip_dns_name(packet, offset)
        if offset + 4 > len(packet):
            raise DnsResolutionError("Truncated DNS question section")
        offset += 4

    for _ in range(ancount):
        offset = _skip_dns_name(packet, offset)
        if offset + 10 > len(packet):
            raise DnsResolutionError("Truncated DNS answer record header")
        rtype, rclass, ttl, rdlength = struct.unpack(
            "!HHIH", packet[offset : offset + 10]
        )
        offset += 10
        if offset + rdlength > len(packet):
            raise DnsResolutionError("Truncated DNS answer RDATA")
        rdata = packet[offset : offset + rdlength]
        offset += rdlength

        if rtype == DNS_TYPE_A and rclass == DNS_CLASS_IN and rdlength == 4:
            return socket.inet_ntoa(rdata), ttl

    raise DnsResolutionError("No A record found in DNS response")


class _DnsQueryProtocol(asyncio.DatagramProtocol):
    """Single-shot UDP protocol waiting for a matching DNS response."""

    def __init__(self, future: asyncio.Future[bytes]) -> None:
        self._future = future

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if not self._future.done():
            self._future.set_result(data)

    def error_received(self, exc: Exception) -> None:
        if not self._future.done():
            self._future.set_exception(exc)

    def connection_lost(self, exc: Exception | None) -> None:
        if exc is not None and not self._future.done():
            self._future.set_exception(exc)


class AsyncExternalDnsResolver:
    """Async IPv4 DNS resolver that queries an explicit DNS server with TTL caching."""

    def __init__(
        self,
        dns_server: str = "8.8.8.8",
        dns_port: int = DNS_PORT,
        timeout: float = DEFAULT_QUERY_TIMEOUT,
    ) -> None:
        self._dns_server = dns_server
        self._dns_port = dns_port
        self._timeout = timeout
        self._lock = asyncio.Lock()
        self._cached_host: str | None = None
        self._cached_ip: str | None = None
        self._expires_at: float = 0.0
        self._next_retry_at: float = 0.0

    @staticmethod
    def _parse_ip_literal(host: str) -> str | None:
        try:
            return str(ipaddress.IPv4Address(host))
        except ValueError:
            return None

    def get_cached_ip(self, host: str) -> tuple[str | None, bool]:
        """Return (ip, is_fresh) from cache without performing network I/O."""
        literal = self._parse_ip_literal(host)
        if literal is not None:
            return literal, True

        if self._cached_host != host or self._cached_ip is None:
            return None, False

        now = time.monotonic()
        is_fresh = now < self._expires_at
        return self._cached_ip, is_fresh

    def should_refresh(self, host: str) -> bool:
        """Return True if a background refresh should be triggered for host."""
        if self._parse_ip_literal(host) is not None:
            return False
        now = time.monotonic()
        if self._cached_host != host or self._cached_ip is None:
            return now >= self._next_retry_at
        return now >= self._expires_at and now >= self._next_retry_at

    async def resolve(self, host: str, *, force: bool = False) -> str:
        """Resolve host to an IPv4 address using the configured DNS server."""
        literal = self._parse_ip_literal(host)
        if literal is not None:
            return literal

        now = time.monotonic()
        if (
            not force
            and self._cached_host == host
            and self._cached_ip is not None
            and now < self._expires_at
        ):
            return self._cached_ip

        async with self._lock:
            now = time.monotonic()
            if (
                not force
                and self._cached_host == host
                and self._cached_ip is not None
                and now < self._expires_at
            ):
                return self._cached_ip

            try:
                ip, ttl = await self._query_udp(host)
            except (DnsResolutionError, OSError, asyncio.TimeoutError) as err:
                self._next_retry_at = time.monotonic() + FAILURE_RETRY_DELAY
                if self._cached_host == host and self._cached_ip is not None:
                    _LOGGER.warning(
                        "Failed to refresh DNS for %s via %s (%s); keeping cached IP %s",
                        host,
                        self._dns_server,
                        err,
                        self._cached_ip,
                    )
                    return self._cached_ip
                raise DnsResolutionError(
                    f"Failed to resolve {host} via {self._dns_server}:{self._dns_port}: {err}"
                ) from err

            clamped_ttl = max(MIN_TTL, min(MAX_TTL, float(ttl)))
            self._cached_host = host
            self._cached_ip = ip
            self._expires_at = time.monotonic() + clamped_ttl
            self._next_retry_at = 0.0
            _LOGGER.debug(
                "Resolved %s -> %s via %s (TTL %ss)",
                host,
                ip,
                self._dns_server,
                int(clamped_ttl),
            )
            return ip

    async def _query_udp(self, host: str) -> tuple[str, int]:
        """Send a single UDP DNS A query and parse the response."""
        loop = asyncio.get_running_loop()
        tx_id = secrets.randbelow(65536)
        query = build_a_query(host, tx_id)
        future: asyncio.Future[bytes] = loop.create_future()

        transport, _ = await loop.create_datagram_endpoint(
            lambda: _DnsQueryProtocol(future),
            remote_addr=(self._dns_server, self._dns_port),
        )
        try:
            transport.sendto(query)
            response = await asyncio.wait_for(future, timeout=self._timeout)
        finally:
            transport.close()

        return parse_a_response(response, tx_id)
