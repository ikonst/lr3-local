"""Unit tests for the async UDP external DNS resolver."""

from __future__ import annotations

import asyncio
import socket
import struct
import time

import pytest

from litter_robot_local_pure.dns_resolver import (
    AsyncExternalDnsResolver,
    DnsResolutionError,
    build_a_query,
    parse_a_response,
)


def _encode_name(name: str) -> bytes:
    return b"".join(
        bytes([len(part)]) + part.encode("ascii") for part in name.rstrip(".").split(".")
    ) + b"\x00"


def _build_dns_response(
    query: bytes,
    *,
    ipv4: str | None = "203.0.113.42",
    ttl: int = 300,
    rcode: int = 0,
    with_cname: bool = False,
) -> bytes:
    """Build a realistic RFC 1035 DNS response (optionally with CNAME + compression pointer)."""
    tx_id = struct.unpack("!H", query[:2])[0]
    question = query[12:]
    flags = 0x8180 | (rcode & 0x0F)

    answers = b""
    ancount = 0
    if rcode == 0 and ipv4 is not None:
        if with_cname:
            cname_target = _encode_name("target.example.net")
            # Pointer to question name at offset 12 (0xC00C)
            answers += struct.pack("!HHHIH", 0xC00C, 5, 1, ttl, len(cname_target))
            answers += cname_target
            ancount += 1
            # A record pointing to cname_target offset
            a_owner = cname_target
        else:
            a_owner = b"\xc0\x0c"

        answers += a_owner
        answers += struct.pack("!HHIH", 1, 1, ttl, 4)
        answers += socket.inet_aton(ipv4)
        ancount += 1

    header = struct.pack("!HHHHHH", tx_id, flags, 1, ancount, 0, 0)
    return header + question + answers


def test_build_and_parse_a_record_and_cname_chain() -> None:
    query = build_a_query("dispatch.prod.iothings.site", 0x1234)
    resp = _build_dns_response(query, ipv4="198.51.100.7", ttl=180, with_cname=True)
    ip, ttl = parse_a_response(resp, 0x1234)
    assert ip == "198.51.100.7"
    assert ttl == 180


def test_parse_response_errors() -> None:
    query = build_a_query("dispatch.prod.iothings.site", 0x4321)

    with pytest.raises(DnsResolutionError, match="mismatch"):
        parse_a_response(_build_dns_response(query), 0x9999)

    with pytest.raises(DnsResolutionError, match="RCODE=3"):
        parse_a_response(_build_dns_response(query, rcode=3), 0x4321)

    with pytest.raises(DnsResolutionError, match="No A record"):
        parse_a_response(_build_dns_response(query, ipv4=None), 0x4321)


class _MockDnsServerProtocol(asyncio.DatagramProtocol):
    def __init__(self, ipv4: str, ttl: int = 120) -> None:
        self.ipv4 = ipv4
        self.ttl = ttl
        self.query_count = 0
        self.fail = False
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.query_count += 1
        assert self.transport is not None
        if self.fail:
            resp = _build_dns_response(data, rcode=2)
        else:
            resp = _build_dns_response(
                data, ipv4=self.ipv4, ttl=self.ttl, with_cname=True
            )
        self.transport.sendto(resp, addr)


def test_async_resolver_caches_and_falls_back_on_transient_failure() -> None:
    async def _run() -> None:
        loop = asyncio.get_running_loop()
        server = _MockDnsServerProtocol("203.0.113.55", ttl=120)
        transport, _ = await loop.create_datagram_endpoint(
            lambda: server, local_addr=("127.0.0.1", 0)
        )
        port = transport.get_extra_info("sockname")[1]
        try:
            resolver = AsyncExternalDnsResolver(dns_server="127.0.0.1", dns_port=port)

            # IP literal bypasses DNS completely
            assert await resolver.resolve("10.0.0.5") == "10.0.0.5"
            assert server.query_count == 0

            # Hostname resolves via mock DNS server and is cached
            ip1 = await resolver.resolve("dispatch.prod.iothings.site")
            ip2 = await resolver.resolve("dispatch.prod.iothings.site")
            assert ip1 == "203.0.113.55"
            assert ip2 == "203.0.113.55"
            assert server.query_count == 1

            # Expire cache and simulate transient DNS outage -> keeps last known IP
            resolver._expires_at = time.monotonic() - 1
            server.fail = True
            ip3 = await resolver.resolve("dispatch.prod.iothings.site")
            assert ip3 == "203.0.113.55"
            assert server.query_count == 2
        finally:
            transport.close()

    asyncio.run(_run())
