"""Asyncio SOCKS4a, SOCKS5, HTTP CONNECT, and multi-hop proxy chain connectors."""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import socket
import struct
import time
from typing import Any


def open_marked_socket(family: int, socktype: int, mark: int = 0x7078) -> socket.socket:
    sock = socket.socket(family, socktype)
    sock.setblocking(False)
    so_mark = getattr(socket, "SO_MARK", None)
    if so_mark is not None:
        try:
            sock.setsockopt(socket.SOL_SOCKET, so_mark, mark)
        except OSError:
            pass
    if socktype == socket.SOCK_STREAM:
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
    return sock


async def open_marked_tcp(
    host: str, port: int, mark: int = 0x7078, timeout: float = 10.0
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    loop = asyncio.get_running_loop()
    infos = await asyncio.wait_for(
        loop.getaddrinfo(host, port, type=socket.SOCK_STREAM),
        timeout=timeout,
    )
    last_err: Exception | None = None
    for family, socktype, _proto, _canon, sockaddr in infos:
        sock = open_marked_socket(family, socktype, mark=mark)
        try:
            await asyncio.wait_for(loop.sock_connect(sock, sockaddr), timeout=timeout)
            return await asyncio.open_connection(sock=sock)
        except Exception as exc:
            last_err = exc
            try:
                sock.close()
            except OSError:
                pass
    raise OSError(f"Connect failed to {host}:{port}: {last_err}")


async def _socks5_handshake(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    target_host: str,
    target_port: int,
    username: str = "",
    password: str = "",
    timeout: float = 10.0,
) -> None:
    methods = b"\x00\x02" if username else b"\x00"
    writer.write(struct.pack("!BB", 5, len(methods)) + methods)
    await asyncio.wait_for(writer.drain(), timeout=timeout)

    ver, method = struct.unpack("!BB", await asyncio.wait_for(reader.readexactly(2), timeout=timeout))
    if ver != 5 or method == 0xFF:
        raise OSError(f"SOCKS5 auth rejected (ver={ver}, method={method})")

    if method == 0x02:
        u = username.encode("utf-8")
        p = password.encode("utf-8")
        writer.write(struct.pack("!BB", 1, len(u)) + u + struct.pack("!B", len(p)) + p)
        await asyncio.wait_for(writer.drain(), timeout=timeout)
        aver, status = struct.unpack("!BB", await asyncio.wait_for(reader.readexactly(2), timeout=timeout))
        if aver != 1 or status != 0:
            raise OSError(f"SOCKS5 username/password failed (status={status})")

    addr_part: bytes
    try:
        ip = ipaddress.ip_address(target_host)
        if ip.version == 4:
            addr_part = b"\x01" + ip.packed
        else:
            addr_part = b"\x04" + ip.packed
    except ValueError:
        h = target_host.encode("idna")
        if len(h) > 255:
            raise ValueError("Target hostname too long for SOCKS5")
        addr_part = struct.pack("!BB", 3, len(h)) + h

    writer.write(struct.pack("!BBB", 5, 1, 0) + addr_part + struct.pack("!H", target_port))
    await asyncio.wait_for(writer.drain(), timeout=timeout)

    hdr = await asyncio.wait_for(reader.readexactly(4), timeout=timeout)
    rver, rep, _rsv, atyp = struct.unpack("!BBBB", hdr)
    if rver != 5 or rep != 0:
        raise OSError(f"SOCKS5 CONNECT failed with code {rep}")
    if atyp == 1:
        await asyncio.wait_for(reader.readexactly(4 + 2), timeout=timeout)
    elif atyp == 3:
        ln = (await asyncio.wait_for(reader.readexactly(1), timeout=timeout))[0]
        await asyncio.wait_for(reader.readexactly(ln + 2), timeout=timeout)
    elif atyp == 4:
        await asyncio.wait_for(reader.readexactly(16 + 2), timeout=timeout)
    else:
        raise OSError(f"SOCKS5 unknown ATYP {atyp}")


async def _socks4a_handshake(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    target_host: str,
    target_port: int,
    username: str = "",
    timeout: float = 10.0,
) -> None:
    user_b = username.encode("utf-8")
    try:
        ip = ipaddress.ip_address(target_host)
        if ip.version != 4:
            raise OSError("SOCKS4 does not support raw IPv6 literals")
        ip_b = ip.packed
        domain_b = b""
    except ValueError:
        ip_b = b"\x00\x00\x00\x01"
        domain_b = target_host.encode("idna") + b"\x00"

    writer.write(struct.pack("!BBH", 4, 1, target_port) + ip_b + user_b + b"\x00" + domain_b)
    await asyncio.wait_for(writer.drain(), timeout=timeout)

    resp = await asyncio.wait_for(reader.readexactly(8), timeout=timeout)
    _vn, cd = struct.unpack("!BB", resp[:2])
    if cd != 90:
        raise OSError(f"SOCKS4a CONNECT failed (code={cd})")


async def _http_connect_handshake(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    target_host: str,
    target_port: int,
    username: str = "",
    password: str = "",
    timeout: float = 10.0,
) -> None:
    host_fmt = f"[{target_host}]" if ":" in target_host else target_host
    authority = f"{host_fmt}:{target_port}"
    lines = [
        f"CONNECT {authority} HTTP/1.1",
        f"Host: {authority}",
        "Proxy-Connection: Keep-Alive",
    ]
    if username or password:
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        lines.append(f"Proxy-Authorization: Basic {token}")
    lines.extend(["", ""])
    writer.write("\r\n".join(lines).encode("ascii"))
    await asyncio.wait_for(writer.drain(), timeout=timeout)

    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=timeout)
    status_line = head.split(b"\r\n", 1)[0].decode("latin1", errors="replace")
    parts = status_line.split()
    if len(parts) < 2 or not parts[1].startswith("200"):
        raise OSError(f"HTTP CONNECT rejected: {status_line}")


async def _handshake_hop(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    proxy: dict[str, Any],
    next_host: str,
    next_port: int,
    timeout: float,
) -> None:
    ptype = str(proxy.get("type", "socks5")).lower()
    user = str(proxy.get("username", ""))
    pwd = str(proxy.get("password", ""))
    if ptype == "socks5":
        await _socks5_handshake(reader, writer, next_host, next_port, user, pwd, timeout=timeout)
    elif ptype in ("socks4", "socks4a"):
        await _socks4a_handshake(reader, writer, next_host, next_port, user, timeout=timeout)
    elif ptype in ("http", "https", "http_connect"):
        await _http_connect_handshake(reader, writer, next_host, next_port, user, pwd, timeout=timeout)
    else:
        raise ValueError(f"Unsupported proxy type: {ptype}")


def resolve_proxy_hops(proxy: dict[str, Any], all_proxies: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    if str(proxy.get("type", "")).lower() != "chain":
        return [proxy]
    hops: list[dict[str, Any]] = []
    seen: set[str] = set()
    for hop_id in proxy.get("chain_ids", []):
        if hop_id in seen or hop_id not in all_proxies:
            continue
        seen.add(hop_id)
        hop = all_proxies[hop_id]
        if str(hop.get("type", "")).lower() != "chain":
            hops.append(hop)
    if not hops:
        raise ValueError("Proxy chain has no valid hops")
    return hops


async def connect_via_proxy(
    proxy: dict[str, Any],
    all_proxies: dict[str, dict[str, Any]],
    target_host: str,
    target_port: int,
    mark: int = 0x7078,
    timeout: float = 12.0,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    hops = resolve_proxy_hops(proxy, all_proxies)
    first = hops[0]
    reader, writer = await open_marked_tcp(
        str(first["host"]),
        int(first["port"]),
        mark=mark,
        timeout=timeout,
    )
    try:
        for idx, hop in enumerate(hops):
            if idx + 1 < len(hops):
                nxt = hops[idx + 1]
                next_host, next_port = str(nxt["host"]), int(nxt["port"])
            else:
                next_host, next_port = target_host, target_port
            await _handshake_hop(reader, writer, hop, next_host, next_port, timeout=timeout)
        return reader, writer
    except Exception:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        raise


async def test_proxy_connectivity(
    proxy: dict[str, Any],
    all_proxies: dict[str, dict[str, Any]],
    test_host: str = "example.com",
    test_port: int = 80,
    mark: int = 0x7078,
) -> dict[str, Any]:
    t0 = time.monotonic()
    try:
        reader, writer = await connect_via_proxy(
            proxy, all_proxies, test_host, test_port, mark=mark, timeout=8.0
        )
        writer.write(f"HEAD / HTTP/1.1\r\nHost: {test_host}\r\nConnection: close\r\n\r\n".encode("ascii"))
        await asyncio.wait_for(writer.drain(), timeout=5.0)
        line = await asyncio.wait_for(reader.readline(), timeout=5.0)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        ms = int((time.monotonic() - t0) * 1000)
        status = line.decode("latin1", errors="replace").strip()
        return {"ok": bool(status.startswith("HTTP/")), "latency_ms": ms, "detail": status or "Connected"}
    except Exception as exc:
        return {"ok": False, "latency_ms": None, "detail": str(exc)}
