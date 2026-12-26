"""Minimal RFC-1035 FakeIP (198.18.0.0/15) DNS proxy & upstream forwarder."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import struct
import time
from collections import OrderedDict
from typing import Optional

from config import BYPASS_MARK
from proxy_proto import open_marked_socket

FAKEIP_BASE = int(ipaddress.IPv4Address("198.18.0.10"))
FAKEIP_LIMIT = int(ipaddress.IPv4Address("198.19.255.250"))


class FakeIpMap:
    def __init__(self, max_entries: int = 32768) -> None:
        self._domain_to_ip: OrderedDict[str, str] = OrderedDict()
        self._ip_to_domain: dict[str, str] = {}
        self._cursor = FAKEIP_BASE
        self._max_entries = max_entries

    def get_or_alloc(self, domain: str) -> str:
        d = domain.rstrip(".").lower()
        if d in self._domain_to_ip:
            self._domain_to_ip.move_to_end(d)
            return self._domain_to_ip[d]

        if len(self._domain_to_ip) >= self._max_entries:
            old_d, old_ip = self._domain_to_ip.popitem(last=False)
            self._ip_to_domain.pop(old_ip, None)

        ip_str = str(ipaddress.IPv4Address(self._cursor))
        self._cursor += 1
        if self._cursor > FAKEIP_LIMIT:
            self._cursor = FAKEIP_BASE
        # Avoid stomping active entry if wrapped
        old = self._ip_to_domain.get(ip_str)
        if old and old in self._domain_to_ip:
            self._domain_to_ip.pop(old, None)

        self._domain_to_ip[d] = ip_str
        self._ip_to_domain[ip_str] = d
        return ip_str

    def lookup_domain(self, ip_str: str) -> Optional[str]:
        return self._ip_to_domain.get(ip_str)


def parse_qname(packet: bytes, offset: int = 12) -> tuple[str, int, int, int]:
    labels: list[str] = []
    pos = offset
    seen = set()
    jumped_end = -1
    while pos < len(packet):
        if pos in seen:
            raise ValueError("DNS name pointer loop")
        seen.add(pos)
        ln = packet[pos]
        if ln == 0:
            pos += 1
            if jumped_end < 0:
                jumped_end = pos
            break
        if (ln & 0xC0) == 0xC0:
            if pos + 1 >= len(packet):
                raise ValueError("Truncated DNS pointer")
            ptr = ((ln & 0x3F) << 8) | packet[pos + 1]
            if jumped_end < 0:
                jumped_end = pos + 2
            pos = ptr
            continue
        pos += 1
        labels.append(packet[pos : pos + ln].decode("utf-8", errors="replace"))
        pos += ln
    end = jumped_end if jumped_end >= 0 else pos
    if end + 4 > len(packet):
        raise ValueError("Truncated DNS question")
    qtype, qclass = struct.unpack("!HH", packet[end : end + 4])
    return ".".join(labels), qtype, qclass, end + 4


def build_a_response(req: bytes, q_end: int, ip_str: str, ttl: int = 5) -> bytes:
    txid, flags, qdcount, _, _, _ = struct.unpack("!HHHHHH", req[:12])
    rd = flags & 0x0100
    resp_flags = 0x8180 | rd
    hdr = struct.pack("!HHHHHH", txid, resp_flags, qdcount, 1, 0, 0)
    question = req[12:q_end]
    rdata = ipaddress.IPv4Address(ip_str).packed
    answer = struct.pack("!HHHIH", 0xC00C, 1, 1, ttl, 4) + rdata
    return hdr + question + answer


def build_empty_nodata(req: bytes, q_end: int) -> bytes:
    txid, flags, qdcount, _, _, _ = struct.unpack("!HHHHHH", req[:12])
    rd = flags & 0x0100
    resp_flags = 0x8180 | rd
    hdr = struct.pack("!HHHHHH", txid, resp_flags, qdcount, 0, 0, 0)
    return hdr + req[12:q_end]


def get_system_dns_servers() -> list[str]:
    servers: list[str] = []
    for candidate in ("/run/systemd/resolve/resolv.conf", "/etc/resolv.conf"):
        try:
            with open(candidate, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("nameserver "):
                        ip = line.split()[1]
                        if ip not in ("127.0.0.53", "127.0.0.1", "::1") and ip not in servers:
                            servers.append(ip)
        except OSError:
            continue
        if servers:
            break
    if not servers:
        servers = ["1.1.1.1", "8.8.8.8"]
    return servers


async def forward_dns_udp(query: bytes, timeout: float = 3.0) -> Optional[bytes]:
    loop = asyncio.get_running_loop()
    for srv in get_system_dns_servers()[:2]:
        family = socket.AF_INET6 if ":" in srv else socket.AF_INET
        sock = open_marked_socket(family, socket.SOCK_DGRAM, mark=BYPASS_MARK)
        try:
            await loop.sock_sendto(sock, query, (srv, 53))
            resp, _ = await asyncio.wait_for(loop.sock_recvfrom(sock, 4096), timeout=timeout)
            return resp
        except Exception:
            continue
        finally:
            try:
                sock.close()
            except OSError:
                pass
    return None


def _parse_dns_a_or_aaaa(resp: bytes) -> list[str]:
    if len(resp) < 12:
        return []
    _, _, qdcount, ancount, _, _ = struct.unpack("!HHHHHH", resp[:12])
    pos = 12
    for _ in range(qdcount):
        try:
            _, _, _, pos = parse_qname(resp, pos)
        except ValueError:
            return []
    ips: list[str] = []
    for _ in range(ancount):
        if pos >= len(resp):
            break
        # skip name
        if (resp[pos] & 0xC0) == 0xC0:
            pos += 2
        else:
            while pos < len(resp) and resp[pos] != 0:
                pos += 1 + resp[pos]
            pos += 1
        if pos + 10 > len(resp):
            break
        rtype, _rclass, _ttl, rdlen = struct.unpack("!HHIH", resp[pos : pos + 10])
        pos += 10
        if pos + rdlen > len(resp):
            break
        rdata = resp[pos : pos + rdlen]
        pos += rdlen
        if rtype == 1 and rdlen == 4:
            ips.append(str(ipaddress.IPv4Address(rdata)))
        elif rtype == 28 and rdlen == 16:
            ips.append(str(ipaddress.IPv6Address(rdata)))
    return ips


async def resolve_domain_direct(domain: str, prefer_v4: bool = True) -> Optional[str]:
    """Resolve a domain directly via marked UDP DNS (no redirect loop) for Direct rules."""
    txid = int(time.monotonic() * 1000) & 0xFFFF
    labels = b"".join(bytes([len(p)]) + p.encode("idna") for p in domain.rstrip(".").split(".") if p) + b"\x00"
    qtype = 1 if prefer_v4 else 28
    pkt = struct.pack("!HHHHHH", txid, 0x0100, 1, 0, 0, 0) + labels + struct.pack("!HH", qtype, 1)
    resp = await forward_dns_udp(pkt, timeout=3.0)
    if resp:
        ips = _parse_dns_a_or_aaaa(resp)
        if ips:
            return ips[0]
    if prefer_v4:
        qtype = 28
        pkt = struct.pack("!HHHHHH", txid ^ 1, 0x0100, 1, 0, 0, 0) + labels + struct.pack("!HH", qtype, 1)
        resp = await forward_dns_udp(pkt, timeout=3.0)
        if resp:
            ips = _parse_dns_a_or_aaaa(resp)
            if ips:
                return ips[0]
    return None
