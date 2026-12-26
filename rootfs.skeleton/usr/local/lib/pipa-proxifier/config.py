"""Configuration storage and Proxifier-style rule evaluation engine."""

from __future__ import annotations

import copy
import fnmatch
import ipaddress
import json
import os
import uuid
from pathlib import Path
from typing import Any

CONFIG_DIR = Path("/etc/pipa-proxifier")
CONFIG_PATH = CONFIG_DIR / "config.json"
CONTROL_SOCK = Path("/run/pipa-proxifier/control.sock")

PROXY_LISTEN_PORT = 15080
DNS_LISTEN_PORT = 15053
BYPASS_MARK = 0x7078


def default_config() -> dict[str, Any]:
    return {
        "enabled": False,
        "dns_mode": "proxy",  # "proxy" (FakeIP 198.18.0.0/15) or "system"
        "bypass_lan": True,
        "default_action": "direct",  # "direct", "block", or "proxy:<id>"
        "proxies": [],
        "rules": [
            {
                "id": "builtin-lan",
                "name": "Localhost & LAN",
                "enabled": True,
                "apps": "*",
                "hosts": "localhost; *.local; 127.0.0.0/8; 10.0.0.0/8; 172.16.0.0/12; 192.168.0.0/16; ::1/128; fc00::/7; fe80::/10",
                "ports": "*",
                "action": "direct",
            }
        ],
    }


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    cfg = default_config()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg["enabled"] = bool(raw.get("enabled", cfg["enabled"]))
                if raw.get("dns_mode") in ("proxy", "system"):
                    cfg["dns_mode"] = raw["dns_mode"]
                cfg["bypass_lan"] = bool(raw.get("bypass_lan", cfg["bypass_lan"]))
                if isinstance(raw.get("default_action"), str):
                    cfg["default_action"] = raw["default_action"]
                if isinstance(raw.get("proxies"), list):
                    cfg["proxies"] = raw["proxies"]
                if isinstance(raw.get("rules"), list):
                    cfg["rules"] = raw["rules"]
        except (OSError, json.JSONDecodeError):
            pass
    return cfg


def save_config(cfg: dict[str, Any], path: Path = CONFIG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _split_tokens(raw: str) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for chunk in raw.replace(",", ";").replace("\n", ";").split(";"):
        tok = chunk.strip()
        if tok:
            out.append(tok)
    return out


def match_app(pattern_str: str, app_names: list[str]) -> bool:
    tokens = _split_tokens(pattern_str)
    if not tokens or "*" in tokens:
        return True
    lowered = [a.lower() for a in app_names if a]
    if not lowered:
        return False
    for tok in tokens:
        pat = tok.lower()
        for app in lowered:
            if fnmatch.fnmatch(app, pat) or fnmatch.fnmatch(os.path.basename(app), pat):
                return True
    return False


def match_port(port_str: str, port: int) -> bool:
    tokens = _split_tokens(port_str)
    if not tokens or "*" in tokens:
        return True
    for tok in tokens:
        if "-" in tok:
            parts = tok.split("-", 1)
            try:
                lo, hi = int(parts[0].strip()), int(parts[1].strip())
                if lo <= port <= hi:
                    return True
            except ValueError:
                continue
        else:
            try:
                if int(tok) == port:
                    return True
            except ValueError:
                continue
    return False


def match_host(host_str: str, host: str | None, ip_str: str | None) -> bool:
    tokens = _split_tokens(host_str)
    if not tokens or "*" in tokens:
        return True
    candidates = []
    if host:
        candidates.append(host.rstrip(".").lower())
    if ip_str:
        candidates.append(ip_str.lower())
    ip_obj = None
    if ip_str:
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            ip_obj = None

    for tok in tokens:
        t = tok.strip().lower().rstrip(".")
        if not t:
            continue
        if "/" in t and ip_obj is not None:
            try:
                net = ipaddress.ip_network(t, strict=False)
                if ip_obj in net:
                    return True
                continue
            except ValueError:
                pass
        if ip_obj is not None:
            try:
                if ip_obj == ipaddress.ip_address(t):
                    return True
                continue
            except ValueError:
                pass
        for cand in candidates:
            if fnmatch.fnmatch(cand, t):
                return True
            if t.startswith("*.") and cand == t[2:]:
                return True
    return False


def evaluate_rules(
    cfg: dict[str, Any],
    app_names: list[str],
    host: str | None,
    ip_str: str | None,
    port: int,
) -> tuple[str, str]:
    """Return (rule_name, action) for a connection."""
    proxies_by_id = {p.get("id"): p for p in cfg.get("proxies", []) if isinstance(p, dict)}

    for rule in cfg.get("rules", []):
        if not isinstance(rule, dict) or not rule.get("enabled", True):
            continue
        if not match_app(str(rule.get("apps", "*")), app_names):
            continue
        if not match_port(str(rule.get("ports", "*")), port):
            continue
        if not match_host(str(rule.get("hosts", "*")), host, ip_str):
            continue
        action = str(rule.get("action", "direct"))
        if action.startswith("proxy:"):
            pid = action.split(":", 1)[1]
            p = proxies_by_id.get(pid)
            if not p or not p.get("enabled", True):
                continue
        return str(rule.get("name", "Rule")), action

    default_act = str(cfg.get("default_action", "direct"))
    if default_act.startswith("proxy:"):
        pid = default_act.split(":", 1)[1]
        p = proxies_by_id.get(pid)
        if not p or not p.get("enabled", True):
            return "Default (Proxy Disabled -> Direct)", "direct"
    return "Default", default_act


def sanitize_config_for_save(cfg: dict[str, Any]) -> dict[str, Any]:
    out = default_config()
    out["enabled"] = bool(cfg.get("enabled", False))
    out["dns_mode"] = "system" if cfg.get("dns_mode") == "system" else "proxy"
    out["bypass_lan"] = bool(cfg.get("bypass_lan", True))
    out["default_action"] = str(cfg.get("default_action", "direct"))
    out["proxies"] = copy.deepcopy(list(cfg.get("proxies", [])))
    out["rules"] = copy.deepcopy(list(cfg.get("rules", [])))
    return out
