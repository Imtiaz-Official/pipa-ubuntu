"""GTK4 + Libadwaita GUI and CLI client for Proxifier on Linux."""

from __future__ import annotations

import copy
import json
import os
import socket
import sys
import threading
from typing import Any, Callable, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import CONTROL_SOCK, new_id


def rpc_call(payload: dict[str, Any], timeout: float = 10.0) -> dict[str, Any]:
    if not CONTROL_SOCK.exists():
        return {"ok": False, "error": "Proxifier service is not running (sudo systemctl start pipa-proxifierd)."}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(CONTROL_SOCK))
            sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            chunks: list[bytes] = []
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
                if b"\n" in data:
                    break
            raw = b"".join(chunks).decode("utf-8").strip()
            return json.loads(raw) if raw else {"ok": False, "error": "Empty daemon response"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _fmt_bytes(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.2f} MB"


def run_cli(args: list[str]) -> int:
    cmd = args[0] if args else "status"
    if cmd == "status":
        r = rpc_call({"cmd": "get_state"})
        if not r.get("ok"):
            print(f"Error: {r.get('error')}", file=sys.stderr)
            return 1
        st = r.get("stats", {})
        cfg = r.get("config", {})
        print(f"Proxifier: {'ON' if r.get('enabled') else 'OFF'} | DNS: {cfg.get('dns_mode')} | Active: {r.get('active_connections', 0)}")
        print(f"Stats: proxied={st.get('proxied', 0)} direct={st.get('direct', 0)} blocked={st.get('blocked', 0)} errors={st.get('errors', 0)}")
        print(f"Traffic: TX={_fmt_bytes(st.get('tx_bytes', 0))} RX={_fmt_bytes(st.get('rx_bytes', 0))}")
        return 0
    if cmd in ("on", "off"):
        r = rpc_call({"cmd": "set_enabled", "enabled": (cmd == "on")})
        if not r.get("ok"):
            print(f"Error: {r.get('error') or r.get('detail')}", file=sys.stderr)
            return 1
        print(f"Proxifier turned {'ON' if r.get('enabled') else 'OFF'}.")
        return 0
    print("Usage: proxifier [status|on|off]", file=sys.stderr)
    return 1


def launch_gui() -> int:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gtk

    class ProxifierWindow(Adw.ApplicationWindow):
        def __init__(self, app: Adw.Application) -> None:
            super().__init__(application=app, title="Proxifier", default_width=980, default_height=680)
            self.cfg: dict[str, Any] = {}
            self.updating_ui = False
            self.log_paused = False
            self.last_conn_sig: Optional[str] = None

            self.toast_overlay = Adw.ToastOverlay()
            self.set_content(self.toast_overlay)

            toolbar = Adw.ToolbarView()
            self.toast_overlay.set_child(toolbar)

            header = Adw.HeaderBar()
            self.stack = Adw.ViewStack()
            switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
            header.set_title_widget(switcher)

            self.master_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
            self.master_switch.set_tooltip_text("Enable or disable system-wide Proxifier routing")
            self.master_switch.connect("notify::active", self._on_master_toggled)
            master_box = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
            master_box.append(Gtk.Label(label="Routing"))
            master_box.append(self.master_switch)
            header.pack_start(master_box)

            toolbar.add_top_bar(header)
            toolbar.set_content(self.stack)

            self._build_status_tab()
            self._build_proxies_tab()
            self._build_rules_tab()
            self._build_connections_tab()

            self._load_state_async()
            GLib.timeout_add(900, self._poll_connections_tick)

        def _toast(self, text: str) -> None:
            self.toast_overlay.add_toast(Adw.Toast.new(text))

        def _async_rpc(self, payload: dict[str, Any], on_done: Callable[[dict[str, Any]], None]) -> None:
            def _worker() -> None:
                res = rpc_call(payload)
                GLib.idle_add(on_done, res)

            threading.Thread(target=_worker, daemon=True).start()

        # --- TAB 1: STATUS ---
        def _build_status_tab(self) -> None:
            page = Adw.PreferencesPage()
            self.stack.add_titled_with_icon(page, "status", "Status", "network-workgroup-symbolic")

            grp_main = Adw.PreferencesGroup(title="System Routing", description=GLib.markup_escape_text("Intercepts outbound TCP & DNS transparently via nftables and FakeIP (no proxy env vars needed).", -1))
            page.add(grp_main)

            self.status_row = Adw.SwitchRow(title="Proxifier Active", subtitle="Checking daemon...")
            self.status_row.connect("notify::active", self._on_status_switch)
            grp_main.add(self.status_row)

            self.dns_row = Adw.ComboRow(title="Hostname Resolution (DNS)", subtitle="Resolve hostnames through proxy using FakeIP 198.18.0.0/15")
            dns_model = Gtk.StringList.new(["Resolve hostnames through proxy (FakeIP)", "Use system DNS directly"])
            self.dns_row.set_model(dns_model)
            self.dns_row.connect("notify::selected", self._on_dns_changed)
            grp_main.add(self.dns_row)

            grp_stats = Adw.PreferencesGroup(title="Live Counters")
            page.add(grp_stats)
            self.stat_conns_row = Adw.ActionRow(title="Connections", subtitle="0 active")
            self.stat_traffic_row = Adw.ActionRow(title="Transferred", subtitle="TX 0 B / RX 0 B")
            grp_stats.add(self.stat_conns_row)
            grp_stats.add(self.stat_traffic_row)

        # --- TAB 2: PROXIES ---
        def _build_proxies_tab(self) -> None:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=16, margin_bottom=16, margin_start=20, margin_end=20)
            self.stack.add_titled_with_icon(box, "proxies", "Proxy Servers", "network-server-symbolic")

            bar = Gtk.Box(spacing=8)
            bar.append(Gtk.Label(label="Configured SOCKS4a / SOCKS5 / HTTP CONNECT Proxies & Chains", xalign=0, hexpand=True, css_classes=["title-4"]))
            add_btn = Gtk.Button(label="Add Proxy", css_classes=["suggested-action"])
            add_btn.connect("clicked", lambda _b: self._open_proxy_dialog(None))
            chain_btn = Gtk.Button(label="Add Chain")
            chain_btn.connect("clicked", lambda _b: self._open_chain_dialog(None))
            bar.append(chain_btn)
            bar.append(add_btn)
            box.append(bar)

            scroll = Gtk.ScrolledWindow(vexpand=True)
            self.proxies_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
            scroll.set_child(self.proxies_list)
            box.append(scroll)

        def _render_proxies(self) -> None:
            while child := self.proxies_list.get_first_child():
                self.proxies_list.remove(child)
            proxies = self.cfg.get("proxies", [])
            if not proxies:
                self.proxies_list.append(Adw.ActionRow(title="No proxy servers yet", subtitle="Tap 'Add Proxy' to configure a SOCKS5, SOCKS4a, or HTTP CONNECT server."))
                return

            by_id = {p.get("id"): p.get("name", p.get("id")) for p in proxies}
            for idx, proxy in enumerate(proxies):
                ptype = str(proxy.get("type", "socks5")).upper()
                if ptype == "CHAIN":
                    hops = " -> ".join(by_id.get(hid, hid) for hid in proxy.get("chain_ids", []))
                    sub = f"CHAIN: {hops or '(empty)'}"
                else:
                    auth = f" (auth: {proxy.get('username')})" if proxy.get("username") else ""
                    sub = f"{ptype}  {proxy.get('host')}:{proxy.get('port')}{auth}"

                row = Adw.ActionRow(
                    title=GLib.markup_escape_text(str(proxy.get("name", "Proxy")), -1),
                    subtitle=GLib.markup_escape_text(sub, -1),
                )
                sw = Gtk.Switch(active=bool(proxy.get("enabled", True)), valign=Gtk.Align.CENTER)
                sw.connect("notify::active", lambda s, _p, i=idx: self._toggle_proxy(i, s.get_active()))
                row.add_prefix(sw)

                test_btn = Gtk.Button(label="Test", valign=Gtk.Align.CENTER)
                test_btn.connect("clicked", lambda b, p=proxy, r=row: self._test_proxy(b, p, r))
                edit_btn = Gtk.Button(icon_name="document-edit-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Edit")
                edit_btn.connect("clicked", lambda _b, i=idx, p=proxy: self._open_chain_dialog(i) if p.get("type") == "chain" else self._open_proxy_dialog(i))
                del_btn = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Delete")
                del_btn.connect("clicked", lambda _b, i=idx: self._delete_proxy(i))

                row.add_suffix(test_btn)
                row.add_suffix(edit_btn)
                row.add_suffix(del_btn)
                self.proxies_list.append(row)

        # --- TAB 3: RULES ---
        def _build_rules_tab(self) -> None:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=16, margin_bottom=16, margin_start=20, margin_end=20)
            self.stack.add_titled_with_icon(box, "rules", "Proxification Rules", "view-list-symbolic")

            bar = Gtk.Box(spacing=8)
            bar.append(Gtk.Label(label="Top-down Rule Engine (Process, Domain/CIDR, Port -> Action)", xalign=0, hexpand=True, css_classes=["title-4"]))
            add_btn = Gtk.Button(label="Add Rule", css_classes=["suggested-action"])
            add_btn.connect("clicked", lambda _b: self._open_rule_dialog(None))
            bar.append(add_btn)
            box.append(bar)

            scroll = Gtk.ScrolledWindow(vexpand=True)
            self.rules_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
            scroll.set_child(self.rules_list)
            box.append(scroll)

            default_box = Gtk.Box(spacing=10, margin_top=4)
            default_box.append(Gtk.Label(label="Default Fallback Action (unmatched traffic):", xalign=0, hexpand=True))
            self.default_action_dd = Gtk.DropDown()
            self.default_action_dd.connect("notify::selected", self._on_default_action_changed)
            default_box.append(self.default_action_dd)
            box.append(default_box)

        def _action_choices(self) -> list[tuple[str, str]]:
            choices = [("direct", "Direct (Bypass Proxy)"), ("block", "Block Connection")]
            for p in self.cfg.get("proxies", []):
                choices.append((f"proxy:{p.get('id')}", f"Proxy: {p.get('name')} ({p.get('type', '').upper()})"))
            return choices

        def _render_rules(self) -> None:
            while child := self.rules_list.get_first_child():
                self.rules_list.remove(child)

            choices = self._action_choices()
            labels_by_act = dict(choices)

            for idx, rule in enumerate(self.cfg.get("rules", [])):
                act = str(rule.get("action", "direct"))
                act_label = labels_by_act.get(act, act)
                sub = f"Apps: {rule.get('apps', '*')}  |  Hosts: {rule.get('hosts', '*')}  |  Ports: {rule.get('ports', '*')}  ->  {act_label}"
                row = Adw.ActionRow(
                    title=GLib.markup_escape_text(str(rule.get("name", "Rule")), -1),
                    subtitle=GLib.markup_escape_text(sub, -1),
                )
                row.set_subtitle_lines(2)

                sw = Gtk.Switch(active=bool(rule.get("enabled", True)), valign=Gtk.Align.CENTER)
                sw.connect("notify::active", lambda s, _p, i=idx: self._toggle_rule(i, s.get_active()))
                row.add_prefix(sw)

                up_btn = Gtk.Button(icon_name="go-up-symbolic", valign=Gtk.Align.CENTER, sensitive=idx > 0)
                up_btn.connect("clicked", lambda _b, i=idx: self._move_rule(i, -1))
                dn_btn = Gtk.Button(icon_name="go-down-symbolic", valign=Gtk.Align.CENTER, sensitive=idx < len(self.cfg.get("rules", [])) - 1)
                dn_btn.connect("clicked", lambda _b, i=idx: self._move_rule(i, 1))
                edit_btn = Gtk.Button(icon_name="document-edit-symbolic", valign=Gtk.Align.CENTER)
                edit_btn.connect("clicked", lambda _b, i=idx: self._open_rule_dialog(i))
                del_btn = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER)
                del_btn.connect("clicked", lambda _b, i=idx: self._delete_rule(i))

                row.add_suffix(up_btn)
                row.add_suffix(dn_btn)
                row.add_suffix(edit_btn)
                row.add_suffix(del_btn)
                self.rules_list.append(row)

            self.updating_ui = True
            self.default_action_dd.set_model(Gtk.StringList.new([lbl for _k, lbl in choices]))
            cur_def = self.cfg.get("default_action", "direct")
            sel = next((i for i, (k, _l) in enumerate(choices) if k == cur_def), 0)
            self.default_action_dd.set_selected(sel)
            self.updating_ui = False

        # --- TAB 4: CONNECTIONS ---
        def _build_connections_tab(self) -> None:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=16, margin_bottom=16, margin_start=20, margin_end=20)
            self.stack.add_titled_with_icon(box, "connections", "Connections", "utilities-terminal-symbolic")

            bar = Gtk.Box(spacing=8)
            self.filter_entry = Gtk.SearchEntry(placeholder_text="Filter by process, host, rule, or status...", hexpand=True)
            self.filter_entry.connect("search-changed", lambda _e: self._load_connections_async(force=True))
            pause_btn = Gtk.ToggleButton(label="Pause")
            pause_btn.connect("toggled", lambda b: setattr(self, "log_paused", b.get_active()))
            clear_btn = Gtk.Button(label="Clear")
            clear_btn.connect("clicked", lambda _b: self._async_rpc({"cmd": "clear_connections"}, lambda _r: self._load_connections_async(force=True)))
            bar.append(self.filter_entry)
            bar.append(pause_btn)
            bar.append(clear_btn)
            box.append(bar)

            scroll = Gtk.ScrolledWindow(vexpand=True)
            self.conn_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
            scroll.set_child(self.conn_list)
            box.append(scroll)

        # --- STATE SYNC & DIALOGS ---
        def _load_state_async(self) -> None:
            self._async_rpc({"cmd": "get_state"}, self._apply_state)

        def _apply_state(self, res: dict[str, Any]) -> None:
            if not res.get("ok"):
                self.status_row.set_subtitle(str(res.get("error", "Daemon offline")))
                self._toast(str(res.get("error", "Daemon offline")))
                return
            self.cfg = res.get("config", {})
            self.updating_ui = True
            en = bool(res.get("enabled", False))
            self.master_switch.set_active(en)
            self.status_row.set_active(en)
            nft_err = res.get("nft_error", "")
            self.status_row.set_subtitle(f"Error: {nft_err}" if nft_err else ("Intercepting TCP & DNS via nftables" if en else "Idle (all traffic passes unmodified)"))
            self.dns_row.set_selected(0 if self.cfg.get("dns_mode", "proxy") == "proxy" else 1)
            self.updating_ui = False
            self._update_stat_rows(res)
            self._render_proxies()
            self._render_rules()
            self._load_connections_async(force=True)

        def _update_stat_rows(self, res: dict[str, Any]) -> None:
            st = res.get("stats", {})
            act = res.get("active_connections", 0)
            self.stat_conns_row.set_subtitle(
                f"{act} active  |  {st.get('proxied', 0)} proxied  |  {st.get('direct', 0)} direct  |  {st.get('blocked', 0)} blocked  |  {st.get('errors', 0)} errors"
            )
            self.stat_traffic_row.set_subtitle(f"TX {_fmt_bytes(st.get('tx_bytes', 0))}  /  RX {_fmt_bytes(st.get('rx_bytes', 0))}")

        def _save_cfg(self, note: str = "Saved") -> None:
            snapshot = copy.deepcopy(self.cfg)

            def _done(res: dict[str, Any]) -> None:
                if res.get("ok"):
                    self.cfg = res.get("config", self.cfg)
                    self._render_proxies()
                    self._render_rules()
                    self._toast(note)
                else:
                    self._toast(f"Save failed: {res.get('detail') or res.get('error')}")

            self._async_rpc({"cmd": "save_config", "config": snapshot}, _done)

        def _on_master_toggled(self, sw: Gtk.Switch, _p: Any) -> None:
            if self.updating_ui:
                return
            self._set_enabled(sw.get_active())

        def _on_status_switch(self, row: Adw.SwitchRow, _p: Any) -> None:
            if self.updating_ui:
                return
            self._set_enabled(row.get_active())

        def _set_enabled(self, en: bool) -> None:
            self.updating_ui = True
            self.master_switch.set_active(en)
            self.status_row.set_active(en)
            self.updating_ui = False

            def _done(res: dict[str, Any]) -> None:
                if not res.get("ok"):
                    self._toast(f"Routing toggle failed: {res.get('detail') or res.get('error')}")
                self._load_state_async()

            self._async_rpc({"cmd": "set_enabled", "enabled": en}, _done)

        def _on_dns_changed(self, row: Adw.ComboRow, _p: Any) -> None:
            if self.updating_ui or not self.cfg:
                return
            self.cfg["dns_mode"] = "proxy" if row.get_selected() == 0 else "system"
            self._save_cfg("DNS mode updated")

        def _on_default_action_changed(self, dd: Gtk.DropDown, _p: Any) -> None:
            if self.updating_ui or not self.cfg:
                return
            choices = self._action_choices()
            idx = dd.get_selected()
            if 0 <= idx < len(choices):
                self.cfg["default_action"] = choices[idx][0]
                self._save_cfg("Default fallback updated")

        def _toggle_proxy(self, idx: int, active: bool) -> None:
            self.cfg["proxies"][idx]["enabled"] = active
            self._save_cfg("Proxy updated")

        def _delete_proxy(self, idx: int) -> None:
            removed = self.cfg["proxies"].pop(idx)
            pid = removed.get("id")
            for p in self.cfg["proxies"]:
                if isinstance(p.get("chain_ids"), list):
                    p["chain_ids"] = [c for c in p["chain_ids"] if c != pid]
            self._save_cfg(f"Deleted proxy '{removed.get('name')}'")

        def _test_proxy(self, btn: Gtk.Button, proxy: dict[str, Any], row: Adw.ActionRow) -> None:
            btn.set_sensitive(False)
            btn.set_label("...")

            def _done(res: dict[str, Any]) -> None:
                btn.set_sensitive(True)
                btn.set_label("Test")
                r = res.get("result", {}) if res.get("ok") else {"ok": False, "detail": res.get("error")}
                if r.get("ok"):
                    self._toast(f"{proxy.get('name')}: OK ({r.get('latency_ms')} ms)")
                else:
                    self._toast(f"{proxy.get('name')}: FAILED ({r.get('detail')})")

            self._async_rpc({"cmd": "test_proxy", "proxy": proxy}, _done)

        def _toggle_rule(self, idx: int, active: bool) -> None:
            self.cfg["rules"][idx]["enabled"] = active
            self._save_cfg("Rule updated")

        def _move_rule(self, idx: int, delta: int) -> None:
            rules = self.cfg["rules"]
            nxt = idx + delta
            if 0 <= nxt < len(rules):
                rules[idx], rules[nxt] = rules[nxt], rules[idx]
                self._save_cfg("Rule priority updated")

        def _delete_rule(self, idx: int) -> None:
            removed = self.cfg["rules"].pop(idx)
            self._save_cfg(f"Deleted rule '{removed.get('name')}'")

        def _open_proxy_dialog(self, idx: Optional[int]) -> None:
            existing = self.cfg["proxies"][idx] if idx is not None else {}
            dlg = Adw.Window(title="Edit Proxy" if idx is not None else "Add Proxy Server", transient_for=self, modal=True, default_width=440)
            tb = Adw.ToolbarView()
            hdr = Adw.HeaderBar()
            tb.add_top_bar(hdr)
            dlg.set_content(tb)

            save_b = Gtk.Button(label="Save", css_classes=["suggested-action"])
            hdr.pack_end(save_b)

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=16, margin_bottom=16, margin_start=18, margin_end=18)
            tb.set_content(box)

            grp = Adw.PreferencesGroup()
            name_r = Adw.EntryRow(title="Name", text=str(existing.get("name", "My SOCKS5")))
            types = ["socks5", "socks4a", "http"]
            type_r = Adw.ComboRow(title="Protocol", model=Gtk.StringList.new(["SOCKS5", "SOCKS4a", "HTTP CONNECT"]))
            cur_t = str(existing.get("type", "socks5")).lower()
            type_r.set_selected(types.index(cur_t) if cur_t in types else 0)
            host_r = Adw.EntryRow(title="Host / IP", text=str(existing.get("host", "127.0.0.1")))
            port_r = Adw.EntryRow(title="Port", text=str(existing.get("port", 1080)))
            user_r = Adw.EntryRow(title="Username (optional)", text=str(existing.get("username", "")))
            pass_r = Adw.PasswordEntryRow(title="Password (optional)", text=str(existing.get("password", "")))
            for r in (name_r, type_r, host_r, port_r, user_r, pass_r):
                grp.add(r)
            box.append(grp)

            def _save(_b: Any) -> None:
                try:
                    port_val = int(port_r.get_text().strip())
                except ValueError:
                    self._toast("Port must be a number")
                    return
                item = {
                    "id": existing.get("id") or new_id("px"),
                    "name": name_r.get_text().strip() or "Proxy",
                    "type": types[type_r.get_selected()],
                    "host": host_r.get_text().strip() or "127.0.0.1",
                    "port": port_val,
                    "username": user_r.get_text().strip(),
                    "password": pass_r.get_text(),
                    "enabled": bool(existing.get("enabled", True)),
                }
                if idx is not None:
                    self.cfg["proxies"][idx] = item
                else:
                    self.cfg["proxies"].append(item)
                dlg.close()
                self._save_cfg("Proxy saved")

            save_b.connect("clicked", _save)
            dlg.present()

        def _open_chain_dialog(self, idx: Optional[int]) -> None:
            single_proxies = [p for p in self.cfg.get("proxies", []) if p.get("type") != "chain"]
            if len(single_proxies) < 2:
                self._toast("Add at least 2 proxy servers before creating a chain")
                return
            existing = self.cfg["proxies"][idx] if idx is not None else {}
            dlg = Adw.Window(title="Edit Proxy Chain" if idx is not None else "Add Proxy Chain", transient_for=self, modal=True, default_width=440)
            tb = Adw.ToolbarView()
            hdr = Adw.HeaderBar()
            tb.add_top_bar(hdr)
            dlg.set_content(tb)
            save_b = Gtk.Button(label="Save", css_classes=["suggested-action"])
            hdr.pack_end(save_b)

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=16, margin_bottom=16, margin_start=18, margin_end=18)
            tb.set_content(box)
            grp = Adw.PreferencesGroup(description="Traffic hops sequentially from Hop 1 -> Hop 2 -> Target.")
            name_r = Adw.EntryRow(title="Chain Name", text=str(existing.get("name", "Chain")))
            labels = [f"{p.get('name')} ({p.get('host')}:{p.get('port')})" for p in single_proxies]
            ids = [p.get("id") for p in single_proxies]
            cur_hops = existing.get("chain_ids", [ids[0], ids[1]])
            h1 = Adw.ComboRow(title="Hop 1 (Entry)", model=Gtk.StringList.new(labels))
            h2 = Adw.ComboRow(title="Hop 2 (Exit)", model=Gtk.StringList.new(labels))
            h1.set_selected(ids.index(cur_hops[0]) if len(cur_hops) > 0 and cur_hops[0] in ids else 0)
            h2.set_selected(ids.index(cur_hops[1]) if len(cur_hops) > 1 and cur_hops[1] in ids else 1)
            for r in (name_r, h1, h2):
                grp.add(r)
            box.append(grp)

            def _save(_b: Any) -> None:
                c1, c2 = ids[h1.get_selected()], ids[h2.get_selected()]
                if c1 == c2:
                    self._toast("Pick two distinct proxies for a chain")
                    return
                item = {
                    "id": existing.get("id") or new_id("chain"),
                    "name": name_r.get_text().strip() or "Chain",
                    "type": "chain",
                    "chain_ids": [c1, c2],
                    "enabled": bool(existing.get("enabled", True)),
                }
                if idx is not None:
                    self.cfg["proxies"][idx] = item
                else:
                    self.cfg["proxies"].append(item)
                dlg.close()
                self._save_cfg("Chain saved")

            save_b.connect("clicked", _save)
            dlg.present()

        def _open_rule_dialog(self, idx: Optional[int]) -> None:
            existing = self.cfg["rules"][idx] if idx is not None else {}
            dlg = Adw.Window(title="Edit Rule" if idx is not None else "Add Rule", transient_for=self, modal=True, default_width=500)
            tb = Adw.ToolbarView()
            hdr = Adw.HeaderBar()
            tb.add_top_bar(hdr)
            dlg.set_content(tb)
            save_b = Gtk.Button(label="Save", css_classes=["suggested-action"])
            hdr.pack_end(save_b)

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=16, margin_bottom=16, margin_start=18, margin_end=18)
            tb.set_content(box)
            grp = Adw.PreferencesGroup(description="Use ; or , to separate multiple patterns (wildcards *, ? and CIDR ranges supported).")
            name_r = Adw.EntryRow(title="Rule Name", text=str(existing.get("name", "Custom Rule")))
            apps_r = Adw.EntryRow(title="Applications (e.g. chrome; curl; *.exe; *)", text=str(existing.get("apps", "*")))
            hosts_r = Adw.EntryRow(title="Target Hosts / CIDRs (e.g. *.google.com; 10.0.0.0/8; *)", text=str(existing.get("hosts", "*")))
            ports_r = Adw.EntryRow(title="Target Ports (e.g. 80, 443, 8000-8080, *)", text=str(existing.get("ports", "*")))

            choices = self._action_choices()
            act_r = Adw.ComboRow(title="Action", model=Gtk.StringList.new([lbl for _k, lbl in choices]))
            cur_act = str(existing.get("action", "direct"))
            act_r.set_selected(next((i for i, (k, _l) in enumerate(choices) if k == cur_act), 0))
            for r in (name_r, apps_r, hosts_r, ports_r, act_r):
                grp.add(r)
            box.append(grp)

            def _save(_b: Any) -> None:
                item = {
                    "id": existing.get("id") or new_id("rule"),
                    "name": name_r.get_text().strip() or "Rule",
                    "enabled": bool(existing.get("enabled", True)),
                    "apps": apps_r.get_text().strip() or "*",
                    "hosts": hosts_r.get_text().strip() or "*",
                    "ports": ports_r.get_text().strip() or "*",
                    "action": choices[act_r.get_selected()][0],
                }
                if idx is not None:
                    self.cfg["rules"][idx] = item
                else:
                    self.cfg["rules"].append(item)
                dlg.close()
                self._save_cfg("Rule saved")

            save_b.connect("clicked", _save)
            dlg.present()

        def _poll_connections_tick(self) -> bool:
            if not self.log_paused:
                self._load_connections_async(force=False)
            return True

        def _load_connections_async(self, force: bool = False) -> None:
            self._async_rpc({"cmd": "get_connections"}, lambda r: self._render_connections(r, force=force))

        def _render_connections(self, res: dict[str, Any], force: bool = False) -> None:
            if not res.get("ok"):
                return
            self._update_stat_rows(res)
            conns = res.get("connections", [])
            q = self.filter_entry.get_text().strip().lower()
            if q:
                conns = [
                    c for c in conns
                    if q in c.get("process", "").lower()
                    or q in c.get("target", "").lower()
                    or q in c.get("rule", "").lower()
                    or q in c.get("action", "").lower()
                    or q in c.get("status", "").lower()
                ]
            sig = f"{q}:{[(c.get('id'), c.get('status'), c.get('tx_bytes'), c.get('rx_bytes')) for c in conns[:40]]}"
            if not force and sig == self.last_conn_sig:
                return
            self.last_conn_sig = sig

            while child := self.conn_list.get_first_child():
                self.conn_list.remove(child)
            if not conns:
                self.conn_list.append(Adw.ActionRow(title="No matching connections yet", subtitle="Enable Routing and browse or run an app to inspect live connections."))
                return

            for c in conns[:80]:
                pid_s = f" (pid {c['pid']})" if c.get("pid") else ""
                title = f"{c.get('process', 'unknown')}{pid_s}  ->  {c.get('target')}"
                err_s = f"  [{c['error']}]" if c.get("error") else ""
                sub = f"{c.get('time')}  |  Rule: {c.get('rule')}  |  Via: {c.get('action')}  |  TX {_fmt_bytes(c.get('tx_bytes', 0))} / RX {_fmt_bytes(c.get('rx_bytes', 0))}{err_s}"
                row = Adw.ActionRow(
                    title=GLib.markup_escape_text(title, -1),
                    subtitle=GLib.markup_escape_text(sub, -1),
                )
                badge = Gtk.Label(label=str(c.get("status", "")), valign=Gtk.Align.CENTER, css_classes=["caption", "dim-label"])
                row.add_suffix(badge)
                self.conn_list.append(row)

    class ProxifierApp(Adw.Application):
        def __init__(self) -> None:
            super().__init__(application_id="org.pipa.Proxifier")

        def do_activate(self) -> None:
            win = self.props.active_window or ProxifierWindow(self)
            win.present()

    return ProxifierApp().run(None)


def main() -> int:
    if len(sys.argv) > 1:
        return run_cli(sys.argv[1:])
    return launch_gui()


if __name__ == "__main__":
    raise SystemExit(main())
