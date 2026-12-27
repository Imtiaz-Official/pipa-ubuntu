/* extension.js
 * Pipa Controls GNOME Shell Extension (Xiaomi Pad 6 / pipa)
 * Supports GNOME Shell 48 - 51.
 */

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import St from 'gi://St';

import { Extension } from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import { QuickMenuToggle, SystemIndicator } from 'resource:///org/gnome/shell/ui/quickSettings.js';

const DISPLAY_CONFIG_BUS = 'org.gnome.Mutter.DisplayConfig';
const DISPLAY_CONFIG_PATH = '/org/gnome/Mutter/DisplayConfig';

const POWER_PROFILE_ENDPOINTS = [
    {
        busName: 'org.freedesktop.UPower.PowerProfiles',
        objectPath: '/org/freedesktop/UPower/PowerProfiles',
        ifaceName: 'org.freedesktop.UPower.PowerProfiles',
    },
    {
        busName: 'net.hadess.PowerProfiles',
        objectPath: '/net/hadess/PowerProfiles',
        ifaceName: 'net.hadess.PowerProfiles',
    },
];

const UPOWER_BUS = 'org.freedesktop.UPower';
const UPOWER_PATH = '/org/freedesktop/UPower';

const PIPA_CHARGE_CTL = '/usr/local/bin/pipa-charge-ctl';
const PIPA_DT2W_CTL = '/usr/local/bin/pipa-dt2w-ctl';
const PIPA_REFRESH_CTL = '/usr/local/bin/pipa-refresh-ctl';
const BATT_SYSFS_DIR = '/sys/class/power_supply/qcom-battery';
const CHG_SYSFS_DIR = '/sys/class/power_supply/pm8150b-charger';
const DT2W_SYSFS_PATH = '/sys/bus/spi/drivers/NVT-ts-spi/spi4.0/double_tap';
const CHARGE_CONF_PATH = '/etc/pipa-charge-ctl.conf';

const A11Y_APPS_SCHEMA = 'org.gnome.desktop.a11y.applications';
const A11Y_OSK_KEY = 'screen-keyboard-enabled';
const SHELL_SCHEMA = 'org.gnome.shell';
const ENABLED_EXTENSIONS_KEY = 'enabled-extensions';
const GJSOSK_UUID = 'gjsosk@vishram1123.com';
const GJSOSK_INDICATOR_SCHEMA = 'org.gnome.shell.extensions.gjsosk.indicator';
const GJSOSK_VISIBLE_KEY = 'keyboard-visible';
const TOUCHPAD_SCHEMA = 'org.gnome.desktop.peripherals.touchpad';
const TOUCHPAD_EVENTS_KEY = 'send-events';
const POWER_SETTINGS_SCHEMA = 'org.gnome.settings-daemon.plugins.power';
const AMBIENT_ENABLED_KEY = 'ambient-enabled';

const REFRESH_OPTIONS = [
    { id: '60', hz: 60, label: '60' },
    { id: '90', hz: 90, label: '90' },
    { id: '120', hz: 120, label: '120' },
    { id: 'auto', hz: null, label: 'Auto' },
];

const PROFILE_OPTIONS = [
    { id: 'power-saver', label: 'Saver', icon: 'power-profile-power-saver-symbolic' },
    { id: 'balanced', label: 'Balanced', icon: 'power-profile-balanced-symbolic' },
    { id: 'performance', label: 'Perf', icon: 'power-profile-performance-symbolic' },
];

const SCALE_OPTIONS = [
    { id: '1.67', target: 1.67, label: '167%' },
    { id: '2.00', target: 2.0, label: '200%' },
    { id: '2.25', target: 2.25, label: '225%' },
];

const TEXT_DECODER = new TextDecoder('utf-8');

function callDBus(connection, busName, objectPath, interfaceName, methodName, params = null, cancellable = null) {
    return new Promise((resolve, reject) => {
        connection.call(
            busName,
            objectPath,
            interfaceName,
            methodName,
            params,
            null,
            Gio.DBusCallFlags.NONE,
            -1,
            cancellable,
            (conn, res) => {
                try {
                    resolve(conn.call_finish(res));
                } catch (err) {
                    reject(err);
                }
            }
        );
    });
}

function runSubprocess(argv, cancellable = null) {
    return new Promise((resolve, reject) => {
        let proc;
        try {
            proc = Gio.Subprocess.new(
                argv,
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE
            );
        } catch (err) {
            reject(err);
            return;
        }

        proc.communicate_utf8_async(null, cancellable, (p, res) => {
            try {
                const [, stdout, stderr] = p.communicate_utf8_finish(res);
                if (p.get_successful())
                    resolve(stdout ?? '');
                else
                    reject(new Error((stderr || stdout || `Command exited with ${p.get_exit_status()}`).trim()));
            } catch (err) {
                reject(err);
            }
        });
    });
}

function readTextFile(path) {
    try {
        const [ok, bytes] = GLib.file_get_contents(path);
        if (!ok || !bytes)
            return null;
        return TEXT_DECODER.decode(bytes).trim();
    } catch {
        return null;
    }
}

function readIntFile(path, fallback = null) {
    const raw = readTextFile(path);
    if (raw === null || raw === '')
        return fallback;
    const parsed = Number.parseInt(raw, 10);
    return Number.isNaN(parsed) ? fallback : parsed;
}

function parseKeyValueConf(path) {
    const result = {};
    const text = readTextFile(path);
    if (!text)
        return result;

    for (const line of text.split('\n')) {
        const trimmed = line.trim();
        if (!trimmed || trimmed.startsWith('#') || !trimmed.includes('='))
            continue;
        const [k, v] = trimmed.split('=', 2).map(s => s.trim());
        result[k] = v;
    }
    return result;
}

function findRefreshCtlPath() {
    if (GLib.file_test(PIPA_REFRESH_CTL, GLib.FileTest.IS_EXECUTABLE))
        return PIPA_REFRESH_CTL;
    return GLib.find_program_in_path('pipa-refresh-ctl');
}

function getRefreshConfPath() {
    return GLib.build_filenamev([GLib.get_user_config_dir(), 'pipa-refresh.conf']);
}

function readBatteryTelemetry() {
    const capacity = readIntFile(`${BATT_SYSFS_DIR}/capacity`, null);
    const status = readTextFile(`${BATT_SYSFS_DIR}/status`) ?? 'Unknown';
    const voltageUv = readIntFile(`${BATT_SYSFS_DIR}/voltage_now`, 0);
    const currentUa = readIntFile(`${BATT_SYSFS_DIR}/current_now`, 0);
    const acOnline = readIntFile(`${CHG_SYSFS_DIR}/online`, 0) === 1;
    const inputSuspend = readIntFile(`${CHG_SYSFS_DIR}/input_suspend`, 0);

    const conf = parseKeyValueConf(CHARGE_CONF_PATH);
    const parsedLimit = Number.parseInt(conf.limit ?? '0', 10);
    const limitPct = Number.isNaN(parsedLimit) ? 0 : parsedLimit;

    let watts = (voltageUv / 1e6) * (currentUa / 1e6);
    if (status === 'Discharging' && watts > 0)
        watts = -watts;

    return {
        capacity,
        status,
        voltageV: voltageUv / 1e6,
        watts,
        acOnline,
        bypassEnabled: inputSuspend === 2,
        limitEnabled: limitPct > 0,
        limitPct,
    };
}

function formatWatts(watts) {
    if (Math.abs(watts) < 0.05)
        return '0.0 W';
    const sign = watts > 0 ? '+' : '-';
    return `${sign}${Math.abs(watts).toFixed(1)} W`;
}

function createPillButton(labelText, iconName, onClick) {
    const btn = new St.Button({
        style_class: 'pipa-pill-btn',
        can_focus: true,
        toggle_mode: false,
        x_expand: true,
    });

    if (iconName) {
        const box = new St.BoxLayout({
            style_class: 'pipa-pill-btn-box',
            x_align: Clutter.ActorAlign.CENTER,
            y_align: Clutter.ActorAlign.CENTER,
        });
        box.add_child(new St.Icon({
            icon_name: iconName,
            icon_size: 13,
        }));
        const lbl = new St.Label({
            text: labelText,
            y_align: Clutter.ActorAlign.CENTER,
        });
        box.add_child(lbl);
        btn._labelActor = lbl;
        btn.set_child(box);
    } else {
        const lbl = new St.Label({
            text: labelText,
            x_align: Clutter.ActorAlign.CENTER,
            y_align: Clutter.ActorAlign.CENTER,
        });
        btn._labelActor = lbl;
        btn.set_child(lbl);
    }

    btn.connect('clicked', onClick);
    return btn;
}

function createPillSection(titleText, options, onSelect) {
    const container = new St.BoxLayout({
        orientation: Clutter.Orientation.VERTICAL,
        x_expand: true,
        style_class: 'pipa-section-box',
    });

    const title = new St.Label({
        text: titleText,
        style_class: 'pipa-section-title',
        x_align: Clutter.ActorAlign.START,
    });
    container.add_child(title);

    const row = new St.BoxLayout({
        x_expand: true,
        style_class: 'pipa-pill-row',
    });
    container.add_child(row);

    const buttons = new Map();
    for (const opt of options) {
        const btn = createPillButton(opt.label, opt.icon || null, () => onSelect(opt));
        row.add_child(btn);
        buttons.set(opt.id, btn);
    }

    return { container, buttons };
}

const PipaControlsToggle = GObject.registerClass(
class PipaControlsToggle extends QuickMenuToggle {
    _init(ext) {
        const _ = ext.gettext.bind(ext);

        super._init({
            title: _('Pad 6'),
            iconName: 'tablet-symbolic',
            menuEnabled: true,
            toggleMode: false,
        });

        this._ext = ext;
        this._ = _;
        this._cancellable = new Gio.Cancellable();
        this._destroyed = false;
        this._applyingRefresh = false;
        this._syncingUi = false;
        this._chargeBusy = false;
        this._dt2wBusy = false;

        this._currentHz = null;
        this._currentScale = null;
        this._activeProfile = 'balanced';
        this._availableProfiles = new Set(['power-saver', 'balanced', 'performance']);
        this._powerProfileEndpoint = null;
        this._telemetry = readBatteryTelemetry();

        this._settings = ext.getSettings();
        this._a11ySettings = new Gio.Settings({ schema_id: A11Y_APPS_SCHEMA });
        this._shellSettings = new Gio.Settings({ schema_id: SHELL_SCHEMA });
        const schemaSource = Gio.SettingsSchemaSource.get_default();
        const gjsoskSchema = schemaSource?.lookup(GJSOSK_INDICATOR_SCHEMA, true);
        this._gjsoskSettings = gjsoskSchema && gjsoskSchema.has_key(GJSOSK_VISIBLE_KEY)
            ? new Gio.Settings({ settings_schema: gjsoskSchema })
            : null;
        this._touchpadSettings = new Gio.Settings({ schema_id: TOUCHPAD_SCHEMA });
        this._powerSettings = new Gio.Settings({ schema_id: POWER_SETTINGS_SCHEMA });

        this.menu.setHeader('tablet-symbolic', _('Pipa Controls'), _('Xiaomi Pad 6'));

        this._buildMenu();
        this._connectSignals();
        this._syncRefreshModeFromCtl();

        this._refreshPowerProfiles();
        this._refreshDisplayState();
        this._refreshTelemetry();
        this._resetPollTimer();
    }

    _buildMenu() {
        const _ = this._;

        const wrapperItem = new PopupMenu.PopupBaseMenuItem({
            reactive: false,
            can_focus: false,
            style_class: 'pipa-menu-wrapper',
        });

        const scrollView = new St.ScrollView({
            hscrollbar_policy: St.PolicyType.NEVER,
            vscrollbar_policy: St.PolicyType.AUTOMATIC,
            style_class: 'pipa-menu-scroll',
            x_expand: true,
        });
        this._scrollView = scrollView;

        const menuBox = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            style_class: 'pipa-menu-box',
        });
        scrollView.set_child(menuBox);
        wrapperItem.add_child(scrollView);
        this.menu.addMenuItem(wrapperItem);

        // 1. Refresh Rate section
        const refreshSection = createPillSection(
            _('Refresh Rate'),
            REFRESH_OPTIONS.map(o => ({ ...o, label: o.id === 'auto' ? _('Auto') : `${o.hz}` })),
            opt => this._onRefreshOptionSelected(opt)
        );
        this._refreshButtons = refreshSection.buttons;
        menuBox.add_child(refreshSection.container);

        // 2. Power Profile section
        const profileSection = createPillSection(
            _('Power Profile'),
            PROFILE_OPTIONS.map(o => ({ ...o, label: _(o.label) })),
            opt => this._setPowerProfile(opt.id)
        );
        this._profileButtons = profileSection.buttons;
        menuBox.add_child(profileSection.container);

        // 3. Display Scale section (resolved against Mutter supported scales)
        const scaleSection = createPillSection(
            _('Display Scale'),
            SCALE_OPTIONS,
            opt => this._setDisplayScale(opt.target)
        );
        this._scaleButtons = scaleSection.buttons;
        menuBox.add_child(scaleSection.container);

        // 4. Charge, Input & Auto Brightness single compact 5-pill row
        const toggleBox = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            style_class: 'pipa-section-box',
        });
        toggleBox.add_child(new St.Label({
            text: _('Quick Toggles'),
            style_class: 'pipa-section-title',
            x_align: Clutter.ActorAlign.START,
        }));

        const quickRow = new St.BoxLayout({
            x_expand: true,
            style_class: 'pipa-pill-row',
        });
        this._limitBtn = createPillButton('80%', 'battery-level-80-symbolic', () => {
            if (!this._syncingUi && !this._chargeBusy)
                this._onLimitToggled(!this._limitBtn.checked);
        });
        this._bypassBtn = createPillButton(_('Bypass'), 'ac-adapter-symbolic', () => {
            if (!this._syncingUi && !this._chargeBusy)
                this._onBypassToggled(!this._bypassBtn.checked);
        });
        this._oskBtn = createPillButton(_('OSK'), 'input-keyboard-symbolic', () => {
            if (this._syncingUi)
                return;
            if (this._isGjsoskActive()) {
                this._gjsoskSettings.set_boolean(GJSOSK_VISIBLE_KEY, !this._oskBtn.checked);
            } else {
                this._a11ySettings.set_boolean(A11Y_OSK_KEY, !this._oskBtn.checked);
            }
        });
        this._touchpadBtn = createPillButton(_('Pad'), 'input-touchpad-symbolic', () => {
            if (!this._syncingUi)
                this._touchpadSettings.set_string(TOUCHPAD_EVENTS_KEY, this._touchpadBtn.checked ? 'disabled' : 'enabled');
        });
        this._autoBrightBtn = createPillButton(_('ALS'), 'display-brightness-symbolic', () => {
            if (!this._syncingUi)
                this._powerSettings.set_boolean(AMBIENT_ENABLED_KEY, !this._autoBrightBtn.checked);
        });
        quickRow.add_child(this._limitBtn);
        quickRow.add_child(this._bypassBtn);
        quickRow.add_child(this._oskBtn);
        quickRow.add_child(this._touchpadBtn);
        quickRow.add_child(this._autoBrightBtn);
        toggleBox.add_child(quickRow);

        if (GLib.file_test(DT2W_SYSFS_PATH, GLib.FileTest.EXISTS)) {
            const dt2wRow = new St.BoxLayout({
                x_expand: true,
                style_class: 'pipa-pill-row',
            });
            this._dt2wBtn = createPillButton(_('Double Tap Wake'), 'input-tablet-symbolic', () => {
                if (!this._syncingUi && !this._dt2wBusy)
                    this._onDt2wToggled(!this._dt2wBtn.checked);
            });
            dt2wRow.add_child(this._dt2wBtn);
            toggleBox.add_child(dt2wRow);
        } else {
            this._dt2wBtn = null;
        }

        this._syncInputSwitches();
        menuBox.add_child(toggleBox);

        // 5. System OTA Updater launcher row
        const otaBox = new St.BoxLayout({
            x_expand: true,
            style_class: 'pipa-pill-row',
        });
        this._otaBtn = createPillButton(_('System Updates'), 'software-update-available-symbolic', () => {
            this.menu.close();
            if (Main.panel.statusArea.quickSettings?.menu)
                Main.panel.statusArea.quickSettings.menu.close();
            GLib.spawn_command_line_async('/usr/local/bin/pipa-updater-gui');
        });
        otaBox.add_child(this._otaBtn);
        menuBox.add_child(otaBox);

        this._updateScrollMaxHeight();
    }

    _updateScrollMaxHeight() {
        if (!this._scrollView)
            return;
        try {
            const monitor = Main.layoutManager.primaryMonitor;
            const logicalH = monitor?.height ?? 800;
            const maxH = Math.max(180, Math.round(logicalH * 0.42));
            this._scrollView.style = `max-height: ${maxH}px;`;
        } catch {
            this._scrollView.style = 'max-height: 320px;';
        }
    }

    _connectSignals() {
        this._clickedId = this.connect('clicked', () => this.menu.open());

        this._menuOpenId = this.menu.connect('open-state-changed', (_menu, isOpen) => {
            if (isOpen) {
                this._updateScrollMaxHeight();
                this._syncRefreshModeFromCtl();
                this._refreshTelemetry();
                this._refreshDisplayState();
                this._refreshPowerProfiles();
            }
            this._resetPollTimer();
        });

        this._a11yHandlerId = this._a11ySettings.connect(`changed::${A11Y_OSK_KEY}`, () => {
            this._syncInputSwitches();
        });
        this._shellExtHandlerId = this._shellSettings.connect(`changed::${ENABLED_EXTENSIONS_KEY}`, () => {
            this._syncInputSwitches();
        });
        this._gjsoskHandlerId = this._gjsoskSettings
            ? this._gjsoskSettings.connect(`changed::${GJSOSK_VISIBLE_KEY}`, () => {
                this._syncInputSwitches();
            })
            : null;

        this._touchpadHandlerId = this._touchpadSettings.connect(`changed::${TOUCHPAD_EVENTS_KEY}`, () => {
            this._syncInputSwitches();
        });

        this._ambientHandlerId = this._powerSettings.connect(`changed::${AMBIENT_ENABLED_KEY}`, () => {
            this._syncInputSwitches();
        });

        this._extSettingsIds = [
            this._settings.connect('changed::refresh-mode', () => {
                this._updateRefreshButtons();
                this._updateSubtitle();
                if (this._settings.get_string('refresh-mode') === 'auto' && !findRefreshCtlPath())
                    this._scheduleAutoRefresh();
            }),
            this._settings.connect('changed::poll-interval-seconds', () => this._resetPollTimer()),
            this._settings.connect('changed::charge-limit-pct', () => this._syncChargeLabels()),
        ];

        this._monitorsSignalId = Gio.DBus.session.signal_subscribe(
            DISPLAY_CONFIG_BUS,
            DISPLAY_CONFIG_BUS,
            'MonitorsChanged',
            DISPLAY_CONFIG_PATH,
            null,
            Gio.DBusSignalFlags.NONE,
            () => this._refreshDisplayState()
        );

        this._upowerSignalId = Gio.DBus.system.signal_subscribe(
            UPOWER_BUS,
            'org.freedesktop.DBus.Properties',
            'PropertiesChanged',
            UPOWER_PATH,
            null,
            Gio.DBusSignalFlags.NONE,
            () => {
                this._refreshTelemetry();
                if (!findRefreshCtlPath())
                    this._scheduleAutoRefresh();
            }
        );

        this._powerProfileSignalIds = POWER_PROFILE_ENDPOINTS.map(ep =>
            Gio.DBus.system.signal_subscribe(
                ep.busName,
                'org.freedesktop.DBus.Properties',
                'PropertiesChanged',
                ep.objectPath,
                null,
                Gio.DBusSignalFlags.NONE,
                (_conn, _sender, _path, _iface, _sig, params) => {
                    try {
                        const [ifaceName, changed] = params.recursiveUnpack();
                        if (ifaceName === ep.ifaceName && changed) {
                            if ('ActiveProfile' in changed)
                                this._activeProfile = changed.ActiveProfile;
                            if ('Profiles' in changed && Array.isArray(changed.Profiles)) {
                                this._availableProfiles = new Set(
                                    changed.Profiles.map(p => p.Profile).filter(Boolean)
                                );
                            }
                            this._powerProfileEndpoint = ep;
                            this._updateProfileButtons();
                            if (!findRefreshCtlPath())
                                this._scheduleAutoRefresh();
                        }
                    } catch (err) {
                        console.error(`Pipa Controls: PowerProfiles signal parse failed: ${err.message}`);
                    }
                }
            )
        );
    }

    _syncRefreshModeFromCtl() {
        if (!findRefreshCtlPath())
            return;
        const conf = parseKeyValueConf(getRefreshConfPath());
        if (!('auto' in conf))
            return;
        const ctlAuto = conf.auto === '1';
        const curMode = this._settings.get_string('refresh-mode');
        if (ctlAuto && curMode !== 'auto')
            this._settings.set_string('refresh-mode', 'auto');
        else if (!ctlAuto && curMode === 'auto')
            this._settings.set_string('refresh-mode', 'manual');
    }

    _isGjsoskActive() {
        if (!this._gjsoskSettings || !this._shellSettings)
            return false;
        const enabled = this._shellSettings.get_strv(ENABLED_EXTENSIONS_KEY);
        return enabled.includes(GJSOSK_UUID);
    }

    _syncInputSwitches() {
        if (!this._oskBtn || !this._touchpadBtn)
            return;
        this._syncingUi = true;
        try {
            this._oskBtn.checked = this._isGjsoskActive()
                ? this._gjsoskSettings.get_boolean(GJSOSK_VISIBLE_KEY)
                : this._a11ySettings.get_boolean(A11Y_OSK_KEY);
            this._touchpadBtn.checked =
                this._touchpadSettings.get_string(TOUCHPAD_EVENTS_KEY) !== 'disabled';
            if (this._autoBrightBtn && this._powerSettings)
                this._autoBrightBtn.checked = this._powerSettings.get_boolean(AMBIENT_ENABLED_KEY);
        } finally {
            this._syncingUi = false;
        }
    }

    _syncChargeLabels() {
        const limitPct = this._settings.get_int('charge-limit-pct');
        if (this._limitBtn?._labelActor)
            this._limitBtn._labelActor.text = `${limitPct}%`;
    }

    _resetPollTimer() {
        if (this._pollTimerId) {
            GLib.Source.remove(this._pollTimerId);
            this._pollTimerId = null;
        }

        const interval = this.menu.isOpen
            ? 2
            : Math.max(2, this._settings.get_int('poll-interval-seconds'));

        this._pollTimerId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, interval, () => {
            if (this._destroyed) {
                this._pollTimerId = null;
                return GLib.SOURCE_REMOVE;
            }
            this._refreshTelemetry();
            return GLib.SOURCE_CONTINUE;
        });
    }

    _scheduleAutoRefresh() {
        if (this._destroyed || this._settings.get_string('refresh-mode') !== 'auto')
            return;
        if (findRefreshCtlPath())
            return;
        if (this._autoRefreshTimerId)
            GLib.Source.remove(this._autoRefreshTimerId);

        this._autoRefreshTimerId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 250, () => {
            this._autoRefreshTimerId = null;
            if (!this._destroyed && this._settings.get_string('refresh-mode') === 'auto')
                this._applyDynamicAutoRefresh();
            return GLib.SOURCE_REMOVE;
        });
    }

    _computeAutoTargetHz() {
        const { acOnline, capacity } = this._telemetry;
        if (this._activeProfile === 'power-saver')
            return 60;
        if (!acOnline && capacity !== null && capacity <= 20)
            return 60;
        return 120;
    }

    async _applyDynamicAutoRefresh() {
        const targetHz = this._computeAutoTargetHz();
        if (this._currentHz !== null && Math.abs(this._currentHz - targetHz) < 2.0)
            return;
        await this._setDisplayRefreshHz(targetHz, 1);
    }

    async _onRefreshOptionSelected(opt) {
        const ctlPath = findRefreshCtlPath();

        if (opt.id === 'auto') {
            this._settings.set_string('refresh-mode', 'auto');
            this._updateRefreshButtons();
            if (ctlPath) {
                try {
                    await runSubprocess([ctlPath, 'auto', 'on'], this._cancellable);
                    this._refreshDisplayState();
                } catch (err) {
                    if (!err.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                        console.error(`Pipa Controls: pipa-refresh-ctl auto on failed: ${err.message}`);
                }
            } else {
                await this._applyDynamicAutoRefresh();
            }
            return;
        }

        this._settings.set_string('refresh-mode', opt.id);
        this._updateRefreshButtons();

        if (ctlPath) {
            try {
                await runSubprocess([ctlPath, 'auto', 'off'], this._cancellable);
                await runSubprocess([ctlPath, 'set', String(opt.hz), '--persistent'], this._cancellable);
                this._refreshDisplayState();
                return;
            } catch (err) {
                if (!err.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                    console.error(`Pipa Controls: pipa-refresh-ctl set failed, falling back to DisplayConfig: ${err.message}`);
            }
        }

        await this._setDisplayRefreshHz(opt.hz, 2);
    }

    async _refreshDisplayState() {
        try {
            const reply = await callDBus(
                Gio.DBus.session,
                DISPLAY_CONFIG_BUS,
                DISPLAY_CONFIG_PATH,
                DISPLAY_CONFIG_BUS,
                'GetCurrentState',
                null,
                this._cancellable
            );
            if (this._destroyed)
                return;

            const [, monitors, logicalMonitors] = reply.recursiveUnpack();
            const builtin = this._findBuiltinMonitor(monitors);
            if (builtin) {
                const currentMode = builtin[1].find(m => m[6]?.['is-current'] === true);
                if (currentMode)
                    this._currentHz = currentMode[3];
                const builtinConnector = builtin[0][0];
                const lm = logicalMonitors?.find(l => l[5]?.some(m => m[0] === builtinConnector));
                if (lm)
                    this._currentScale = lm[2];
            }

            this._updateRefreshButtons();
            this._updateScaleButtons();
            this._updateSubtitle();

            if (this._settings.get_string('refresh-mode') === 'auto' && !findRefreshCtlPath())
                this._scheduleAutoRefresh();
        } catch (err) {
            if (!err.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                console.error(`Pipa Controls: DisplayConfig GetCurrentState failed: ${err.message}`);
        }
    }

    _findBuiltinMonitor(monitors) {
        if (!Array.isArray(monitors) || monitors.length === 0)
            return null;
        return (
            monitors.find(m => m[2]?.['is-builtin'] === true) ||
            monitors.find(m => m[0]?.[0] === 'DSI-1') ||
            monitors[0]
        );
    }

    async _setDisplayRefreshHz(targetHz, method = 2) {
        if (this._applyingRefresh || this._destroyed)
            return;

        this._applyingRefresh = true;
        try {
            const reply = await callDBus(
                Gio.DBus.session,
                DISPLAY_CONFIG_BUS,
                DISPLAY_CONFIG_PATH,
                DISPLAY_CONFIG_BUS,
                'GetCurrentState',
                null,
                this._cancellable
            );
            if (this._destroyed)
                return;

            const [serial, monitors, logicalMonitors, props] = reply.recursiveUnpack();
            const builtin = this._findBuiltinMonitor(monitors);
            if (!builtin)
                return;

            const builtinConnector = builtin[0][0];
            const modes = builtin[1];
            const currentMode = modes.find(m => m[6]?.['is-current'] === true) || modes[0];
            if (!currentMode)
                return;

            const [curWidth, curHeight] = [currentMode[1], currentMode[2]];
            const candidates = modes
                .filter(m => m[1] === curWidth && m[2] === curHeight)
                .sort((a, b) => Math.abs(a[3] - targetHz) - Math.abs(b[3] - targetHz));

            const chosenMode = candidates[0];
            if (!chosenMode || Math.abs(chosenMode[3] - targetHz) > 5.0)
                return;

            if (currentMode[0] === chosenMode[0]) {
                this._currentHz = chosenMode[3];
                this._updateRefreshButtons();
                this._updateSubtitle();
                return;
            }

            const monitorByConnector = new Map();
            for (const mon of monitors) {
                const connector = mon[0][0];
                const cur = mon[1].find(m => m[6]?.['is-current'] === true) || mon[1][0];
                const underscan = mon[2]?.['is-underscanning'] === true;
                monitorByConnector.set(connector, {
                    modeId: cur?.[0],
                    underscan,
                });
            }

            const packedLogical = logicalMonitors.map(lm => [
                lm[0],
                lm[1],
                lm[2],
                lm[3],
                lm[4],
                lm[5].map(m => {
                    const connector = m[0];
                    const info = monitorByConnector.get(connector);
                    const modeId = connector === builtinConnector ? chosenMode[0] : info?.modeId;
                    const monProps = {};
                    if (info?.underscan)
                        monProps['enable_underscanning'] = new GLib.Variant('b', true);
                    return [connector, modeId, monProps];
                }),
            ]);

            const applyProps = {};
            if (props && 'layout-mode' in props)
                applyProps['layout-mode'] = new GLib.Variant('u', props['layout-mode']);

            const params = new GLib.Variant(
                '(uua(iiduba(ssa{sv}))a{sv})',
                [serial, method, packedLogical, applyProps]
            );

            await callDBus(
                Gio.DBus.session,
                DISPLAY_CONFIG_BUS,
                DISPLAY_CONFIG_PATH,
                DISPLAY_CONFIG_BUS,
                'ApplyMonitorsConfig',
                params,
                this._cancellable
            );

            if (!this._destroyed) {
                this._currentHz = chosenMode[3];
                this._updateRefreshButtons();
                this._updateSubtitle();
            }
        } catch (err) {
            if (!err.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                console.error(`Pipa Controls: ApplyMonitorsConfig failed: ${err.message}`);
        } finally {
            this._applyingRefresh = false;
        }
    }

    _updateScaleButtons() {
        if (!this._scaleButtons)
            return;
        for (const opt of SCALE_OPTIONS) {
            const btn = this._scaleButtons.get(opt.id);
            if (!btn)
                continue;
            btn.checked = this._currentScale !== null && Math.abs(this._currentScale - opt.target) < 0.05;
        }
    }

    async _setDisplayScale(requestedScale) {
        if (this._applyingRefresh || this._destroyed)
            return;
        this._applyingRefresh = true;
        try {
            const reply = await callDBus(
                Gio.DBus.session,
                DISPLAY_CONFIG_BUS,
                DISPLAY_CONFIG_PATH,
                DISPLAY_CONFIG_BUS,
                'GetCurrentState',
                null,
                this._cancellable
            );
            if (this._destroyed)
                return;

            const [serial, monitors, logicalMonitors, props] = reply.recursiveUnpack();
            const builtin = this._findBuiltinMonitor(monitors);
            if (!builtin)
                return;

            const builtinConnector = builtin[0][0];
            const currentMode = builtin[1].find(m => m[6]?.['is-current'] === true) || builtin[1][0];
            const supported = Array.isArray(currentMode?.[5]) && currentMode[5].length > 0
                ? currentMode[5]
                : [requestedScale];
            const targetScale = supported.reduce(
                (best, s) => (Math.abs(s - requestedScale) < Math.abs(best - requestedScale) ? s : best),
                supported[0]
            );

            const monitorByConnector = new Map();
            for (const mon of monitors) {
                const cur = mon[1].find(m => m[6]?.['is-current'] === true) || mon[1][0];
                monitorByConnector.set(mon[0][0], {
                    modeId: cur?.[0],
                    underscan: mon[2]?.['is-underscanning'] === true,
                });
            }

            const packedLogical = logicalMonitors.map(lm => {
                const hasBuiltin = lm[5].some(m => m[0] === builtinConnector);
                return [
                    lm[0],
                    lm[1],
                    hasBuiltin ? targetScale : lm[2],
                    lm[3],
                    lm[4],
                    lm[5].map(m => {
                        const info = monitorByConnector.get(m[0]);
                        const monProps = info?.underscan
                            ? { enable_underscanning: new GLib.Variant('b', true) }
                            : {};
                        return [m[0], info?.modeId, monProps];
                    }),
                ];
            });

            const applyProps = {};
            if (props && 'layout-mode' in props)
                applyProps['layout-mode'] = new GLib.Variant('u', props['layout-mode']);

            await callDBus(
                Gio.DBus.session,
                DISPLAY_CONFIG_BUS,
                DISPLAY_CONFIG_PATH,
                DISPLAY_CONFIG_BUS,
                'ApplyMonitorsConfig',
                new GLib.Variant('(uua(iiduba(ssa{sv}))a{sv})', [serial, 2, packedLogical, applyProps]),
                this._cancellable
            );

            if (!this._destroyed) {
                this._currentScale = targetScale;
                this._updateScaleButtons();
            }
        } catch (err) {
            if (!err.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                console.error(`Pipa Controls: set scale failed: ${err.message}`);
        } finally {
            this._applyingRefresh = false;
        }
    }

    _updateRefreshButtons() {
        const mode = this._settings.get_string('refresh-mode');
        const currentRounded = this._currentHz !== null ? Math.round(this._currentHz) : null;

        for (const opt of REFRESH_OPTIONS) {
            const btn = this._refreshButtons.get(opt.id);
            if (!btn)
                continue;

            let selected = false;
            if (mode === 'auto')
                selected = opt.id === 'auto';
            else if (opt.hz !== null && currentRounded !== null)
                selected = Math.abs(currentRounded - opt.hz) <= 2;
            else
                selected = mode === opt.id;

            btn.checked = selected;
            if (opt.id === 'auto' && btn._labelActor) {
                btn._labelActor.text = mode === 'auto' && currentRounded
                    ? `${this._('Auto')} (${currentRounded})`
                    : this._('Auto');
            }
        }
    }

    async _refreshPowerProfiles() {
        for (const ep of POWER_PROFILE_ENDPOINTS) {
            try {
                const reply = await callDBus(
                    Gio.DBus.system,
                    ep.busName,
                    ep.objectPath,
                    'org.freedesktop.DBus.Properties',
                    'GetAll',
                    new GLib.Variant('(s)', [ep.ifaceName]),
                    this._cancellable
                );
                if (this._destroyed)
                    return;

                const [allProps] = reply.recursiveUnpack();
                this._powerProfileEndpoint = ep;
                if (allProps.ActiveProfile)
                    this._activeProfile = allProps.ActiveProfile;
                if (Array.isArray(allProps.Profiles)) {
                    this._availableProfiles = new Set(
                        allProps.Profiles.map(p => p.Profile).filter(Boolean)
                    );
                }
                this._updateProfileButtons();
                return;
            } catch {
                // Try next PowerProfiles endpoint
            }
        }
    }

    async _setPowerProfile(profileId) {
        const ep = this._powerProfileEndpoint || POWER_PROFILE_ENDPOINTS[0];
        try {
            await callDBus(
                Gio.DBus.system,
                ep.busName,
                ep.objectPath,
                'org.freedesktop.DBus.Properties',
                'Set',
                new GLib.Variant('(ssv)', [
                    ep.ifaceName,
                    'ActiveProfile',
                    new GLib.Variant('s', profileId),
                ]),
                this._cancellable
            );
            if (!this._destroyed) {
                this._activeProfile = profileId;
                this._updateProfileButtons();
                if (!findRefreshCtlPath())
                    this._scheduleAutoRefresh();
            }
        } catch (err) {
            if (!err.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                console.error(`Pipa Controls: failed to set power profile ${profileId}: ${err.message}`);
        }
    }

    _updateProfileButtons() {
        for (const opt of PROFILE_OPTIONS) {
            const btn = this._profileButtons.get(opt.id);
            if (!btn)
                continue;
            btn.reactive = this._availableProfiles.has(opt.id);
            btn.checked = this._activeProfile === opt.id;
        }
    }

    _refreshTelemetry() {
        if (this._destroyed)
            return;

        const prevAc = this._telemetry?.acOnline;
        const t = readBatteryTelemetry();
        this._telemetry = t;

        this._syncChargeLabels();

        const pctStr = t.capacity !== null ? `${t.capacity}%` : '--%';
        const voltStr = t.voltageV > 0 ? `${t.voltageV.toFixed(2)} V` : '';
        const wattStr = t.bypassEnabled
            ? this._('Wall Bypass')
            : `${formatWatts(t.watts)}${voltStr ? ` (${voltStr})` : ''}`;
        this.menu.setHeader('tablet-symbolic', _('Pipa Controls'), `${pctStr} · ${t.status} · ${wattStr}`);

        this._syncingUi = true;
        try {
            this._limitBtn.checked = t.limitEnabled;
            this._bypassBtn.checked = t.bypassEnabled;
            if (this._dt2wBtn)
                this._dt2wBtn.checked = readIntFile(DT2W_SYSFS_PATH, 0) === 1;
        } finally {
            this._syncingUi = false;
        }

        this._updateSubtitle();

        if (prevAc !== undefined && prevAc !== t.acOnline && !findRefreshCtlPath())
            this._scheduleAutoRefresh();
    }

    async _runChargeCtl(args) {
        if (this._chargeBusy || this._destroyed)
            return;

        this._chargeBusy = true;
        this._limitBtn.reactive = false;
        this._bypassBtn.reactive = false;
        try {
            await runSubprocess(['pkexec', PIPA_CHARGE_CTL, ...args], this._cancellable);
        } catch (err) {
            if (!err.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                console.error(`Pipa Controls: pipa-charge-ctl ${args.join(' ')} failed: ${err.message}`);
        } finally {
            this._chargeBusy = false;
            if (!this._destroyed) {
                this._limitBtn.reactive = true;
                this._bypassBtn.reactive = true;
                this._refreshTelemetry();
            }
        }
    }

    _onLimitToggled(enable) {
        const limitPct = this._settings.get_int('charge-limit-pct');
        this._runChargeCtl(enable ? ['limit', String(limitPct)] : ['limit', 'off']);
    }

    _onBypassToggled(enable) {
        this._runChargeCtl(['bypass', enable ? 'on' : 'off']);
    }

    async _onDt2wToggled(enable) {
        if (this._dt2wBusy || this._destroyed || !this._dt2wBtn)
            return;

        this._dt2wBusy = true;
        this._dt2wBtn.reactive = false;
        try {
            await runSubprocess(['pkexec', PIPA_DT2W_CTL, enable ? 'on' : 'off'], this._cancellable);
        } catch (err) {
            if (!err.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                console.error(`Pipa Controls: pipa-dt2w-ctl ${enable ? 'on' : 'off'} failed: ${err.message}`);
        } finally {
            this._dt2wBusy = false;
            if (!this._destroyed) {
                if (this._dt2wBtn)
                    this._dt2wBtn.reactive = true;
                this._refreshTelemetry();
            }
        }
    }

    _updateSubtitle() {
        const t = this._telemetry;
        const mode = this._settings.get_string('refresh-mode');
        const hzRounded = this._currentHz !== null ? Math.round(this._currentHz) : null;
        const hzPart = hzRounded
            ? (mode === 'auto' ? `Auto ${hzRounded}` : `${hzRounded} Hz`)
            : null;

        const parts = [];
        if (hzPart)
            parts.push(hzPart);

        if (t.capacity !== null)
            parts.push(`${t.capacity}%`);

        if (t.bypassEnabled)
            parts.push(this._('Bypass'));

        this.subtitle = parts.join(' · ');
    }

    destroy() {
        this._destroyed = true;

        if (this._cancellable) {
            this._cancellable.cancel();
            this._cancellable = null;
        }
        if (this._pollTimerId) {
            GLib.Source.remove(this._pollTimerId);
            this._pollTimerId = null;
        }
        if (this._autoRefreshTimerId) {
            GLib.Source.remove(this._autoRefreshTimerId);
            this._autoRefreshTimerId = null;
        }
        if (this._clickedId) {
            this.disconnect(this._clickedId);
            this._clickedId = null;
        }
        if (this._menuOpenId && this.menu) {
            this.menu.disconnect(this._menuOpenId);
            this._menuOpenId = null;
        }
        if (this._a11yHandlerId && this._a11ySettings) {
            this._a11ySettings.disconnect(this._a11yHandlerId);
            this._a11yHandlerId = null;
        }
        if (this._shellExtHandlerId && this._shellSettings) {
            this._shellSettings.disconnect(this._shellExtHandlerId);
            this._shellExtHandlerId = null;
        }
        if (this._gjsoskHandlerId && this._gjsoskSettings) {
            this._gjsoskSettings.disconnect(this._gjsoskHandlerId);
            this._gjsoskHandlerId = null;
        }
        if (this._touchpadHandlerId && this._touchpadSettings) {
            this._touchpadSettings.disconnect(this._touchpadHandlerId);
            this._touchpadHandlerId = null;
        }
        if (this._ambientHandlerId && this._powerSettings) {
            this._powerSettings.disconnect(this._ambientHandlerId);
            this._ambientHandlerId = null;
        }
        if (this._extSettingsIds && this._settings) {
            for (const id of this._extSettingsIds)
                this._settings.disconnect(id);
            this._extSettingsIds = null;
        }
        if (this._monitorsSignalId) {
            Gio.DBus.session.signal_unsubscribe(this._monitorsSignalId);
            this._monitorsSignalId = null;
        }
        if (this._upowerSignalId) {
            Gio.DBus.system.signal_unsubscribe(this._upowerSignalId);
            this._upowerSignalId = null;
        }
        if (this._powerProfileSignalIds) {
            for (const id of this._powerProfileSignalIds)
                Gio.DBus.system.signal_unsubscribe(id);
            this._powerProfileSignalIds = null;
        }

        this._settings = null;
        this._a11ySettings = null;
        this._shellSettings = null;
        this._gjsoskSettings = null;
        this._touchpadSettings = null;
        this._powerSettings = null;

        super.destroy();
    }
});

const PipaNetSpeedButton = GObject.registerClass(
class PipaNetSpeedButton extends PanelMenu.Button {
    _init() {
        super._init(0.5, 'Pipa Net Speed');
        this._destroyed = false;
        this._prevRx = null;
        this._prevTx = null;
        this._prevUs = 0;
        this._baseRx = null;
        this._baseTx = null;
        this._timerId = null;

        const box = new St.BoxLayout({
            style_class: 'panel-status-menu-box pipa-netspeed-box',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._downLabel = new St.Label({
            text: '↓ 0 KB/s',
            style_class: 'pipa-netspeed-col pipa-netspeed-down',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._upLabel = new St.Label({
            text: '↑ 0 KB/s',
            style_class: 'pipa-netspeed-col pipa-netspeed-up',
            y_align: Clutter.ActorAlign.CENTER,
        });
        box.add_child(this._downLabel);
        box.add_child(this._upLabel);
        this.add_child(box);

        this._ifaceItem = new PopupMenu.PopupMenuItem('Interface: --', { reactive: false });
        this._downItem = new PopupMenu.PopupMenuItem('Download: 0 KB/s (Total: 0 KB)', { reactive: false });
        this._upItem = new PopupMenu.PopupMenuItem('Upload: 0 KB/s (Total: 0 KB)', { reactive: false });
        this._downItem.label.add_style_class_name('pipa-netspeed-menu-item');
        this._upItem.label.add_style_class_name('pipa-netspeed-menu-item');
        this.menu.addMenuItem(this._ifaceItem);
        this.menu.addMenuItem(this._downItem);
        this.menu.addMenuItem(this._upItem);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        const resetItem = new PopupMenu.PopupMenuItem('Reset Session Totals');
        resetItem.connect('activate', () => {
            const snap = this._readNetCounters();
            this._baseRx = snap.rx;
            this._baseTx = snap.tx;
            this._update();
        });
        this.menu.addMenuItem(resetItem);

        this._update();
        this._timerId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 1, () => {
            if (this._destroyed) {
                this._timerId = null;
                return GLib.SOURCE_REMOVE;
            }
            this._update();
            return GLib.SOURCE_CONTINUE;
        });
    }

    _readNetCounters() {
        const raw = readTextFile('/proc/net/dev');
        let rx = 0;
        let tx = 0;
        const active = [];
        if (raw) {
            const lines = raw.split('\n');
            for (let i = 2; i < lines.length; i++) {
                const line = lines[i].trim();
                const colonIdx = line.indexOf(':');
                if (colonIdx <= 0)
                    continue;
                const iface = line.slice(0, colonIdx).trim();
                if (iface === 'lo' ||
                    iface.startsWith('docker') ||
                    iface.startsWith('veth') ||
                    iface.startsWith('virbr') ||
                    iface.startsWith('br-') ||
                    iface.startsWith('cni'))
                    continue;

                const cols = line.slice(colonIdx + 1).trim().split(/\s+/);
                if (cols.length < 10)
                    continue;
                const ifaceRx = Number.parseInt(cols[0], 10);
                const ifaceTx = Number.parseInt(cols[8], 10);
                if (Number.isFinite(ifaceRx) && Number.isFinite(ifaceTx)) {
                    rx += ifaceRx;
                    tx += ifaceTx;
                    if (ifaceRx > 0 || ifaceTx > 0)
                        active.push(iface);
                }
            }
        }
        return { rx, tx, ifaces: active };
    }

    _formatRate(bps) {
        if (!Number.isFinite(bps) || bps <= 0)
            return '0 KB/s';
        const kb = bps / 1024;
        if (kb < 0.05)
            return '0 KB/s';
        if (kb < 1024)
            return `${kb >= 100 ? Math.round(kb) : kb.toFixed(1)} KB/s`;
        const mb = kb / 1024;
        if (mb < 1024)
            return `${mb >= 100 ? Math.round(mb) : mb.toFixed(1)} MB/s`;
        const gb = mb / 1024;
        return `${gb.toFixed(2)} GB/s`;
    }

    _formatTotal(bytes) {
        if (!Number.isFinite(bytes) || bytes <= 0)
            return '0 KB';
        const kb = bytes / 1024;
        if (kb < 0.05)
            return '0 KB';
        if (kb < 1024)
            return `${kb >= 100 ? Math.round(kb) : kb.toFixed(1)} KB`;
        const units = ['MB', 'GB', 'TB'];
        let val = kb / 1024;
        let idx = 0;
        while (val >= 1024 && idx < units.length - 1) {
            val /= 1024;
            idx++;
        }
        return `${val.toFixed(val >= 100 ? 0 : 1)} ${units[idx]}`;
    }

    _update() {
        if (this._destroyed)
            return;
        const nowUs = GLib.get_monotonic_time();
        const snap = this._readNetCounters();

        if (this._baseRx === null || snap.rx < this._baseRx)
            this._baseRx = snap.rx;
        if (this._baseTx === null || snap.tx < this._baseTx)
            this._baseTx = snap.tx;

        let rxRate = 0;
        let txRate = 0;
        if (this._prevRx !== null && this._prevUs > 0 && nowUs > this._prevUs) {
            const dt = (nowUs - this._prevUs) / 1e6;
            if (snap.rx >= this._prevRx)
                rxRate = (snap.rx - this._prevRx) / dt;
            if (snap.tx >= this._prevTx)
                txRate = (snap.tx - this._prevTx) / dt;
        }

        this._prevRx = snap.rx;
        this._prevTx = snap.tx;
        this._prevUs = nowUs;

        const downStr = this._formatRate(rxRate);
        const upStr = this._formatRate(txRate);
        const nextDown = `↓ ${downStr}`;
        const nextUp = `↑ ${upStr}`;
        if (this._downLabel.text !== nextDown)
            this._downLabel.text = nextDown;
        if (this._upLabel.text !== nextUp)
            this._upLabel.text = nextUp;

        if (this.menu?.isOpen) {
            this._ifaceItem.label.text = `Interface: ${snap.ifaces.length ? snap.ifaces.join(', ') : 'Offline'}`;
            this._downItem.label.text = `Download: ${downStr}  (Total: ${this._formatTotal(snap.rx - this._baseRx)})`;
            this._upItem.label.text = `Upload: ${upStr}  (Total: ${this._formatTotal(snap.tx - this._baseTx)})`;
        }
    }

    destroy() {
        this._destroyed = true;
        if (this._timerId) {
            GLib.Source.remove(this._timerId);
            this._timerId = null;
        }
        super.destroy();
    }
});

const PipaControlsIndicator = GObject.registerClass(
class PipaControlsIndicator extends SystemIndicator {
    _init(ext) {
        super._init();
        this._toggle = new PipaControlsToggle(ext);
        this.quickSettingsItems.push(this._toggle);
    }

    destroy() {
        for (const item of this.quickSettingsItems)
            item.destroy();
        this.quickSettingsItems = [];
        super.destroy();
    }
});

class TabletCursorGuard {
    constructor() {
        this._seat = null;
        this._tracker = null;
        this._inhibited = false;
        this._penActive = false;
        this._syncIdleId = null;

        try {
            this._seat = global.stage.context.get_backend().get_default_seat()
                ?? Clutter.get_default_backend().get_default_seat();
            this._tracker = global.backend?.get_cursor_tracker?.() ?? null;
        } catch {
            return;
        }
        if (!this._seat || !this._tracker)
            return;

        this._seat.connectObject(
            'notify::touch-mode', () => this._scheduleSync(),
            'device-added', () => this._scheduleSync(),
            'device-removed', () => this._scheduleSync(),
            this
        );
        global.stage.connectObject(
            'captured-event', (_stage, event) => {
                const et = event.type();
                if (et === Clutter.EventType.PROXIMITY_IN) {
                    this._penActive = true;
                    this._sync();
                } else if (et === Clutter.EventType.PROXIMITY_OUT) {
                    this._penActive = false;
                    this._scheduleSync();
                }
                return Clutter.EVENT_PROPAGATE;
            },
            this
        );
        Main.screenShield?.connectObject('active-changed', () => this._scheduleSync(), this);
        this._sync();
    }

    _hasPhysicalPointer() {
        try {
            for (const dev of this._seat.list_devices()) {
                const dtype = dev.get_device_type();
                if (dtype !== Clutter.InputDeviceType.POINTER_DEVICE &&
                    dtype !== Clutter.InputDeviceType.TOUCHPAD_DEVICE)
                    continue;
                const node = dev.get_device_node?.() ?? '';
                const name = dev.get_device_name?.() ?? '';
                if (node.startsWith('/dev/input/') && !/virtual|xtest/i.test(name))
                    return true;
            }
        } catch {
            return false;
        }
        return false;
    }

    _scheduleSync() {
        if (this._syncIdleId)
            return;
        this._syncIdleId = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._syncIdleId = null;
            this._sync();
            return GLib.SOURCE_REMOVE;
        });
    }

    _sync() {
        if (!this._tracker || !this._seat)
            return;
        const shouldHide = !this._penActive && (this._seat.get_touch_mode() || !this._hasPhysicalPointer());
        if (shouldHide && !this._inhibited) {
            this._tracker.inhibit_cursor_visibility();
            this._inhibited = true;
        } else if (!shouldHide && this._inhibited) {
            this._tracker.uninhibit_cursor_visibility();
            this._inhibited = false;
        }
    }

    destroy() {
        if (this._syncIdleId) {
            GLib.Source.remove(this._syncIdleId);
            this._syncIdleId = null;
        }
        this._seat?.disconnectObject(this);
        global.stage?.disconnectObject(this);
        Main.screenShield?.disconnectObject(this);
        if (this._inhibited && this._tracker) {
            this._tracker.uninhibit_cursor_visibility();
            this._inhibited = false;
        }
        this._tracker = null;
        this._seat = null;
    }
}

export default class PipaControlsExtension extends Extension {
    enable() {
        this._cursorGuard = new TabletCursorGuard();
        this._indicator = new PipaControlsIndicator(this);
        Main.panel.statusArea.quickSettings.addExternalIndicator(this._indicator);

        this._netSpeed = new PipaNetSpeedButton();
        Main.panel.addToStatusArea('pipa-net-speed', this._netSpeed, 0, 'right');
        try {
            const rightBox = Main.panel._rightBox;
            const qsContainer = Main.panel.statusArea.quickSettings?.container;
            if (rightBox && qsContainer && qsContainer.get_parent() === rightBox)
                rightBox.set_child_below_sibling(this._netSpeed.container, qsContainer);
        } catch {
            // Keep default right-box position if GNOME internals differ
        }
    }

    disable() {
        if (this._cursorGuard) {
            this._cursorGuard.destroy();
            this._cursorGuard = null;
        }
        if (this._netSpeed) {
            this._netSpeed.destroy();
            this._netSpeed = null;
        }
        if (this._indicator) {
            this._indicator.destroy();
            this._indicator = null;
        }
    }
}
