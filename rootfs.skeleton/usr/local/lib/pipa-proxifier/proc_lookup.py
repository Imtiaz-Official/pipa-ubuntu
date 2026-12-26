"""Fast socket inode -> process name/PID resolution via /proc."""

from __future__ import annotations

import ipaddress
import os
import pwd
import struct
from typing import Optional


def _encode_proc_addr(ip_str: str, is_v6: bool) -> str:
    ip = ipaddress.ip_address(ip_str)
    if not is_v6:
        b = ip.packed
        # /proc/net/tcp stores IPv4 in little-endian 32-bit hex
        val = struct.unpack("<I", b)[0]
        return f"{val:08X}"
    b = ip.packed
    words = struct.unpack("<4I", b)
    return "".join(f"{w:08X}" for w in words)


def _find_socket_inode(
    client_ip: str,
    client_port: int,
    orig_ip: str,
    orig_port: int,
    is_v6: bool,
) -> tuple[Optional[int], Optional[int]]:
    proc_path = "/proc/net/tcp6" if is_v6 else "/proc/net/tcp"
    try:
        lip = _encode_proc_addr(client_ip, is_v6)
        rip = _encode_proc_addr(orig_ip, is_v6)
    except ValueError:
        return None, None

    target_local = f"{lip}:{client_port:04X}"
    target_remote = f"{rip}:{orig_port:04X}"
    try:
        with open(proc_path, "r", encoding="ascii", errors="ignore") as f:
            next(f, None)
            for line in f:
                parts = line.split()
                if len(parts) < 10:
                    continue
                if parts[1] == target_local and parts[2] == target_remote:
                    try:
                        return int(parts[7]), int(parts[9])
                    except ValueError:
                        return None, None
    except OSError:
        return None, None
    return None, None


def _pid_info(pid_str: str) -> list[str]:
    names: list[str] = []
    try:
        with open(f"/proc/{pid_str}/comm", "r", encoding="utf-8", errors="replace") as f:
            comm = f.read().strip()
            if comm:
                names.append(comm)
    except OSError:
        pass
    try:
        exe = os.readlink(f"/proc/{pid_str}/exe")
        base = os.path.basename(exe)
        if base and base not in names:
            names.append(base)
    except OSError:
        pass
    try:
        with open(f"/proc/{pid_str}/cmdline", "rb") as f:
            raw = f.read(1024).split(b"\x00")
            for arg_b in raw[:4]:
                arg = arg_b.decode("utf-8", errors="replace")
                if arg.lower().endswith(".exe"):
                    names.append(os.path.basename(arg))
    except OSError:
        pass
    return names


def identify_process(
    client_ip: str,
    client_port: int,
    orig_ip: str,
    orig_port: int,
    is_v6: bool,
) -> tuple[Optional[int], str, list[str]]:
    """Return (pid, primary_name, match_candidates)."""
    uid, inode = _find_socket_inode(client_ip, client_port, orig_ip, orig_port, is_v6)
    if inode is None:
        return None, "unknown", []

    needle = f"socket:[{inode}]"
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return None, f"uid:{uid}", []

    # Check UID-matching processes first for speed
    ordered: list[str] = []
    rest: list[str] = []
    for p in pids:
        try:
            st = os.stat(f"/proc/{p}")
            if uid is not None and st.st_uid == uid:
                ordered.append(p)
            else:
                rest.append(p)
        except OSError:
            continue

    for pid_str in ordered + rest:
        fd_dir = f"/proc/{pid_str}/fd"
        try:
            for fd in os.listdir(fd_dir):
                try:
                    if os.readlink(f"{fd_dir}/{fd}") == needle:
                        names = _pid_info(pid_str)
                        primary = names[-1] if names and names[-1].lower().endswith(".exe") else (names[0] if names else f"pid:{pid_str}")
                        return int(pid_str), primary, names
                except OSError:
                    continue
        except OSError:
            continue

    user_label = f"uid:{uid}"
    if uid is not None:
        try:
            user_label = pwd.getpwuid(uid).pw_name
        except KeyError:
            pass
    return None, user_label, [user_label]
