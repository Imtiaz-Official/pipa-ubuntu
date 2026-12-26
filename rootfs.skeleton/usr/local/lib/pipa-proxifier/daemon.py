"""Privileged transparent routing daemon for Proxifier on Linux."""

from __future__ import annotations

import asyncio
import copy
import grp
import ipaddress
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import (
    BYPASS_MARK,
    CONFIG_PATH,
    CONTROL_SOCK,
    DNS_LISTEN_PORT,
    PROXY_LISTEN_PORT,
    evaluate_rules,
    load_config,
    sanitize_config_for_save,
    save_config,
)
from dns_proxy import (
    FakeIpMap,
    build_a_response,
    build_empty_nodata,
    forward_dns_udp,
    parse_qname,
    resolve_domain_direct,
)
from proc_lookup import identify_process
from proxy_proto import connect_via_proxy, open_marked_tcp, test_proxy_connectivity

SOL_IP = 0
SO_ORIGINAL_DST = 80
SOL_IPV6 = 41
IP6T_SO_ORIGINAL_DST = 80
NFT_TABLE = "pipa_proxifier"


def _get_original_dst(sock: socket.socket, is_v6: bool) -> tuple[str, int]:
    if not is_v6:
        raw = sock.getsockopt(SOL_IP, SO_ORIGINAL_DST, 16)
        _fam, port, addr_bytes = struct.unpack("!HH4s8x", raw)
        return str(ipaddress.IPv4Address(addr_bytes)), port
    raw = sock.getsockopt(SOL_IPV6, IP6T_SO_ORIGINAL_DST, 28)
    _fam, port, _flow, addr_bytes, _scope = struct.unpack("!HHI16sI", raw)
    ip = ipaddress.IPv6Address(addr_bytes)
    if ip.ipv4_mapped:
        return str(ip.ipv4_mapped), port
    return str(ip), port


def apply_nftables(enabled: bool, dns_mode: str) -> tuple[bool, str]:
    subprocess.run(["/usr/sbin/nft", "delete", "table", "inet", NFT_TABLE], capture_output=True)
    if not enabled:
        return True, "disabled"

    dns_rules = ""
    if dns_mode == "proxy":
        dns_rules = (
            f"        udp dport 53 redirect to :{DNS_LISTEN_PORT}\n"
            f"        tcp dport 53 redirect to :{DNS_LISTEN_PORT}\n"
        )

    ruleset = (
        f"table inet {NFT_TABLE} {{\n"
        "    chain output {\n"
        "        type nat hook output priority dstnat; policy accept;\n"
        f"        meta mark 0x{BYPASS_MARK:x} accept\n"
        f"{dns_rules}"
        '        oifname "lo" accept\n'
        "        fib daddr type local accept\n"
        "        ip daddr { 127.0.0.0/8, 169.254.0.0/16, 224.0.0.0/4, 255.255.255.255 } accept\n"
        "        ip6 daddr { ::1/128, fe80::/10, ff00::/8 } accept\n"
        f"        meta l4proto tcp redirect to :{PROXY_LISTEN_PORT}\n"
        "    }\n"
        "}\n"
    )
    res = subprocess.run(
        ["/usr/sbin/nft", "-f", "-"],
        input=ruleset,
        text=True,
        capture_output=True,
    )
    if res.returncode != 0:
        return False, res.stderr.strip() or f"nft exit {res.returncode}"
    return True, "active"


class DnsUdpProtocol(asyncio.DatagramProtocol):
    def __init__(self, daemon: "ProxifierDaemon") -> None:
        self.daemon = daemon
        self.transport: Optional[asyncio.DatagramTransport] = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[Any, ...]) -> None:
        asyncio.create_task(self._handle(data, addr))

    async def _handle(self, data: bytes, addr: tuple[Any, ...]) -> None:
        resp = await self.daemon.handle_dns_packet(data)
        if resp and self.transport:
            try:
                self.transport.sendto(resp, addr)
            except OSError:
                pass


class ProxifierDaemon:
    def __init__(self) -> None:
        self.cfg: dict[str, Any] = load_config(CONFIG_PATH)
        save_config(self.cfg, CONFIG_PATH)
        self.fakeip = FakeIpMap()
        self.connections: deque[dict[str, Any]] = deque(maxlen=500)
        self.conn_seq = 0
        self.active_count = 0
        self.stats = {"proxied": 0, "direct": 0, "blocked": 0, "errors": 0, "tx_bytes": 0, "rx_bytes": 0}
        self.nft_error: str = ""
        self._servers: list[Any] = []
        self._transports: list[asyncio.BaseTransport] = []
        self._stop_event = asyncio.Event()

    async def handle_dns_packet(self, data: bytes) -> Optional[bytes]:
        if len(data) < 12:
            return None
        try:
            qname, qtype, qclass, q_end = parse_qname(data, 12)
        except ValueError:
            return await forward_dns_udp(data)

        clean_name = qname.rstrip(".").lower()
        is_local = (not clean_name) or ("." not in clean_name) or clean_name.endswith(".local")
        if self.cfg.get("dns_mode") == "proxy" and qclass == 1 and not is_local:
            if qtype == 1:  # A
                fake = self.fakeip.get_or_alloc(clean_name)
                return build_a_response(data, q_end, fake, ttl=5)
            if qtype == 28:  # AAAA -> force IPv4 FakeIP so proxy handles domain resolution
                return build_empty_nodata(data, q_end)
        return await forward_dns_udp(data)

    async def _pipe_stream(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, entry: dict[str, Any], key: str
    ) -> None:
        try:
            while True:
                chunk = await reader.read(65536)
                if not chunk:
                    break
                writer.write(chunk)
                await writer.drain()
                n = len(chunk)
                entry[key] += n
                self.stats[key] += n
        except Exception:
            pass
        finally:
            try:
                if writer.can_write_eof():
                    writer.write_eof()
            except Exception:
                pass

    async def handle_tcp_client(
        self, client_r: asyncio.StreamReader, client_w: asyncio.StreamWriter, is_v6: bool
    ) -> None:
        sock = client_w.get_extra_info("socket")
        peer = client_w.get_extra_info("peername")
        if not sock or not peer:
            client_w.close()
            return
        client_ip, client_port = peer[0], int(peer[1])
        if client_ip.startswith("::ffff:"):
            client_ip = client_ip[7:]

        try:
            orig_ip, orig_port = _get_original_dst(sock, is_v6)
        except OSError:
            client_w.close()
            return

        pid, proc_name, proc_candidates = identify_process(
            client_ip, client_port, orig_ip, orig_port, is_v6
        )
        domain = self.fakeip.lookup_domain(orig_ip)
        display_host = domain or orig_ip

        rule_name, action = evaluate_rules(
            self.cfg,
            proc_candidates or [proc_name],
            domain,
            None if domain else orig_ip,
            orig_port,
        )

        self.conn_seq += 1
        proxies_by_id = {p.get("id"): p for p in self.cfg.get("proxies", []) if isinstance(p, dict)}
        action_label = "Direct"
        if action == "block":
            action_label = "Block"
        elif action.startswith("proxy:"):
            pid_key = action.split(":", 1)[1]
            p = proxies_by_id.get(pid_key)
            if p:
                action_label = f"{p.get('type', 'proxy').upper()} {p.get('name', pid_key)}"
            else:
                action_label = "Direct (missing proxy)"
                action = "direct"

        entry: dict[str, Any] = {
            "id": self.conn_seq,
            "time": time.strftime("%H:%M:%S"),
            "pid": pid or 0,
            "process": proc_name,
            "target": f"{display_host}:{orig_port}",
            "host": display_host,
            "ip": orig_ip,
            "port": orig_port,
            "rule": rule_name,
            "action": action_label,
            "status": "Connecting",
            "tx_bytes": 0,
            "rx_bytes": 0,
            "error": "",
        }
        self.connections.append(entry)

        if action == "block":
            entry["status"] = "Blocked"
            self.stats["blocked"] += 1
            client_w.close()
            return

        remote_r: Optional[asyncio.StreamReader] = None
        remote_w: Optional[asyncio.StreamWriter] = None
        self.active_count += 1
        try:
            if action.startswith("proxy:"):
                proxy = proxies_by_id[action.split(":", 1)[1]]
                target = domain or orig_ip
                remote_r, remote_w = await connect_via_proxy(
                    proxy, proxies_by_id, target, orig_port, mark=BYPASS_MARK, timeout=12.0
                )
                self.stats["proxied"] += 1
            else:
                connect_ip = orig_ip
                if domain and self.fakeip.lookup_domain(orig_ip):
                    resolved = await resolve_domain_direct(domain, prefer_v4=True)
                    if not resolved:
                        raise OSError(f"DNS resolution failed for {domain}")
                    connect_ip = resolved
                    entry["ip"] = resolved
                remote_r, remote_w = await open_marked_tcp(
                    connect_ip, orig_port, mark=BYPASS_MARK, timeout=10.0
                )
                self.stats["direct"] += 1

            entry["status"] = "Active"
            t1 = asyncio.create_task(self._pipe_stream(client_r, remote_w, entry, "tx_bytes"))
            t2 = asyncio.create_task(self._pipe_stream(remote_r, client_w, entry, "rx_bytes"))
            await asyncio.gather(t1, t2, return_exceptions=True)
            entry["status"] = "Closed"
        except Exception as exc:
            entry["status"] = "Error"
            entry["error"] = str(exc)
            self.stats["errors"] += 1
        finally:
            self.active_count = max(0, self.active_count - 1)
            for w in (client_w, remote_w):
                if w is not None:
                    try:
                        w.close()
                    except Exception:
                        pass

    def _refresh_nft(self) -> tuple[bool, str]:
        ok, detail = apply_nftables(bool(self.cfg.get("enabled")), str(self.cfg.get("dns_mode", "proxy")))
        self.nft_error = "" if ok else detail
        return ok, detail

    async def handle_control(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=15.0)
            if not line:
                return
            req = json.loads(line.decode("utf-8"))
            cmd = req.get("cmd", "")
            resp: dict[str, Any]

            if cmd == "get_state":
                resp = {
                    "ok": True,
                    "enabled": bool(self.cfg.get("enabled")),
                    "nft_error": self.nft_error,
                    "active_connections": self.active_count,
                    "stats": dict(self.stats),
                    "config": self.cfg,
                }
            elif cmd == "set_enabled":
                self.cfg["enabled"] = bool(req.get("enabled", False))
                save_config(self.cfg, CONFIG_PATH)
                ok, detail = self._refresh_nft()
                resp = {"ok": ok, "enabled": self.cfg["enabled"], "detail": detail}
            elif cmd == "save_config":
                new_cfg = sanitize_config_for_save(req.get("config", {}))
                self.cfg = new_cfg
                save_config(self.cfg, CONFIG_PATH)
                ok, detail = self._refresh_nft()
                resp = {"ok": ok, "config": self.cfg, "detail": detail}
            elif cmd == "get_connections":
                resp = {
                    "ok": True,
                    "enabled": bool(self.cfg.get("enabled")),
                    "active_connections": self.active_count,
                    "stats": dict(self.stats),
                    "connections": list(reversed(self.connections)),
                }
            elif cmd == "clear_connections":
                self.connections.clear()
                resp = {"ok": True}
            elif cmd == "test_proxy":
                proxy = req.get("proxy")
                proxies_by_id = {p.get("id"): p for p in self.cfg.get("proxies", []) if isinstance(p, dict)}
                if isinstance(proxy, dict):
                    res = await test_proxy_connectivity(proxy, proxies_by_id, mark=BYPASS_MARK)
                    resp = {"ok": True, "result": res}
                else:
                    resp = {"ok": False, "error": "Missing proxy object"}
            else:
                resp = {"ok": False, "error": f"Unknown command: {cmd}"}

            writer.write((json.dumps(resp) + "\n").encode("utf-8"))
            await writer.drain()
        except Exception as exc:
            try:
                writer.write((json.dumps({"ok": False, "error": str(exc)}) + "\n").encode("utf-8"))
                await writer.drain()
            except Exception:
                pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def handle_dns_tcp(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            hdr = await asyncio.wait_for(reader.readexactly(2), timeout=5.0)
            ln = struct.unpack("!H", hdr)[0]
            pkt = await asyncio.wait_for(reader.readexactly(ln), timeout=5.0)
            resp = await self.handle_dns_packet(pkt)
            if resp:
                writer.write(struct.pack("!H", len(resp)) + resp)
                await writer.drain()
        except Exception:
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def run(self) -> None:
        loop = asyncio.get_running_loop()

        # IPv4 + IPv6 transparent TCP servers
        s4 = await asyncio.start_server(
            lambda r, w: self.handle_tcp_client(r, w, False),
            host="127.0.0.1",
            port=PROXY_LISTEN_PORT,
            reuse_address=True,
        )
        self._servers.append(s4)

        try:
            sock6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            sock6.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            sock6.bind(("::1", PROXY_LISTEN_PORT))
            sock6.listen(256)
            sock6.setblocking(False)
            s6 = await asyncio.start_server(
                lambda r, w: self.handle_tcp_client(r, w, True),
                sock=sock6,
            )
            self._servers.append(s6)
        except OSError:
            pass

        # UDP DNS servers
        t4, _ = await loop.create_datagram_endpoint(
            lambda: DnsUdpProtocol(self),
            local_addr=("127.0.0.1", DNS_LISTEN_PORT),
        )
        self._transports.append(t4)
        try:
            t6, _ = await loop.create_datagram_endpoint(
                lambda: DnsUdpProtocol(self),
                local_addr=("::1", DNS_LISTEN_PORT),
                family=socket.AF_INET6,
            )
            self._transports.append(t6)
        except OSError:
            pass

        # TCP DNS server
        ds4 = await asyncio.start_server(self.handle_dns_tcp, host="127.0.0.1", port=DNS_LISTEN_PORT, reuse_address=True)
        self._servers.append(ds4)

        # Control UNIX socket (accessible by sudo group users cleanly)
        CONTROL_SOCK.parent.mkdir(parents=True, exist_ok=True)
        if CONTROL_SOCK.exists():
            CONTROL_SOCK.unlink()
        cs = await asyncio.start_unix_server(self.handle_control, path=str(CONTROL_SOCK))
        os.chmod(CONTROL_SOCK, 0o660)
        try:
            sudo_gid = grp.getgrnam("sudo").gr_gid
            os.chown(CONTROL_SOCK, 0, sudo_gid)
        except KeyError:
            pass
        self._servers.append(cs)

        self._refresh_nft()
        print(
            f"Proxifier daemon ready (tcp=:{PROXY_LISTEN_PORT}, dns=:{DNS_LISTEN_PORT}, enabled={self.cfg.get('enabled')})",
            flush=True,
        )

        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self._stop_event.set)

        try:
            await self._stop_event.wait()
        finally:
            apply_nftables(False, "system")
            for srv in self._servers:
                srv.close()
            for tr in self._transports:
                tr.close()
            if CONTROL_SOCK.exists():
                try:
                    CONTROL_SOCK.unlink()
                except OSError:
                    pass


def main() -> int:
    daemon = ProxifierDaemon()
    asyncio.run(daemon.run())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
