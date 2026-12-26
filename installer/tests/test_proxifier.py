import asyncio
import struct
import sys
from pathlib import Path

PROXIFIER_LIB = Path(__file__).resolve().parents[2] / "rootfs.skeleton" / "usr" / "local" / "lib" / "pipa-proxifier"
sys.path.insert(0, str(PROXIFIER_LIB))

import config as px_cfg
import dns_proxy as px_dns
import proxy_proto as px_proto


def test_rule_matching_app_host_port_and_priority():
    cfg = px_cfg.default_config()
    cfg["proxies"] = [
        {"id": "px-1", "name": "LocalSocks", "type": "socks5", "host": "127.0.0.1", "port": 1080, "enabled": True},
        {"id": "px-off", "name": "DisabledProxy", "type": "socks5", "host": "127.0.0.1", "port": 1081, "enabled": False},
    ]
    cfg["rules"].append(
        {
            "id": "r1",
            "name": "BlockAds",
            "enabled": True,
            "apps": "*",
            "hosts": "*.doubleclick.net; ads.example.com",
            "ports": "80, 443",
            "action": "block",
        }
    )
    cfg["rules"].append(
        {
            "id": "r2",
            "name": "ChromeToProxy",
            "enabled": True,
            "apps": "chrome; google-chrome*",
            "hosts": "*",
            "ports": "*",
            "action": "proxy:px-1",
        }
    )
    cfg["default_action"] = "direct"

    assert px_cfg.evaluate_rules(cfg, ["curl"], None, "192.168.10.5", 22) == ("Localhost & LAN", "direct")
    assert px_cfg.evaluate_rules(cfg, ["chrome"], "g.doubleclick.net", None, 443) == ("BlockAds", "block")
    assert px_cfg.evaluate_rules(cfg, ["chrome"], "doubleclick.net", None, 443) == ("BlockAds", "block")
    assert px_cfg.evaluate_rules(cfg, ["google-chrome-stable"], "example.org", None, 8443) == ("ChromeToProxy", "proxy:px-1")
    assert px_cfg.evaluate_rules(cfg, ["curl"], "example.org", None, 443) == ("Default", "direct")


def test_port_range_and_disabled_proxy_fallback():
    cfg = px_cfg.default_config()
    cfg["proxies"] = [
        {"id": "px-off", "name": "Off", "type": "http", "host": "127.0.0.1", "port": 8080, "enabled": False}
    ]
    cfg["rules"].append(
        {"id": "r-range", "name": "Ports", "enabled": True, "apps": "*", "hosts": "*", "ports": "8000-8090", "action": "proxy:px-off"}
    )
    cfg["default_action"] = "proxy:px-off"
    assert px_cfg.match_port("80, 8000-8090", 8080) is True
    assert px_cfg.match_port("80, 8000-8090", 443) is False
    assert px_cfg.evaluate_rules(cfg, ["curl"], "example.com", None, 8080) == ("Default (Proxy Disabled -> Direct)", "direct")


def test_fakeip_map_and_dns_wire_roundtrip():
    fmap = px_dns.FakeIpMap(max_entries=4)
    ip1 = fmap.get_or_alloc("Example.COM.")
    ip2 = fmap.get_or_alloc("another.org")
    assert ip1.startswith("198.18.")
    assert ip1 != ip2
    assert fmap.lookup_domain(ip1) == "example.com"

    # Build minimal DNS A query for example.com
    qname_wire = b"\x07example\x03com\x00"
    req = struct.pack("!HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0) + qname_wire + struct.pack("!HH", 1, 1)
    domain, qtype, qclass, q_end = px_dns.parse_qname(req, 12)
    assert domain == "example.com"
    assert qtype == 1 and qclass == 1
    resp = px_dns.build_a_response(req, q_end, ip1, ttl=5)
    assert px_dns._parse_dns_a_or_aaaa(resp) == [ip1]


def test_socks5_and_chain_handshake_roundtrip():
    async def _run():
        seen_targets = []

        async def handle_socks5(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
            hdr = await reader.readexactly(2)
            nmethods = hdr[1]
            await reader.readexactly(nmethods)
            writer.write(b"\x05\x00")
            await writer.drain()
            ver, cmd, _rsv, atyp = await reader.readexactly(4)
            assert ver == 5 and cmd == 1 and atyp == 3
            ln = (await reader.readexactly(1))[0]
            host = (await reader.readexactly(ln)).decode()
            port = struct.unpack("!H", await reader.readexactly(2))[0]
            seen_targets.append((host, port))
            writer.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x1f\x90")
            await writer.drain()
            data = await reader.read(64)
            writer.write(b"ECHO:" + data)
            await writer.drain()
            writer.close()

        srv = await asyncio.start_server(handle_socks5, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        try:
            proxies = {"p1": {"id": "p1", "type": "socks5", "host": "127.0.0.1", "port": port, "enabled": True}}
            r, w = await px_proto.connect_via_proxy(proxies["p1"], proxies, "target.test", 443)
            w.write(b"hello")
            await w.drain()
            reply = await r.readexactly(10)
            assert reply == b"ECHO:hello"
            w.close()
        finally:
            srv.close()
            await srv.wait_closed()
        assert seen_targets == [("target.test", 443)]

    asyncio.run(_run())
