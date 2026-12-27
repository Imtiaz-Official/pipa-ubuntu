/* extension.js
 * Keeps GNOME login (GDM) and lock screen (UnlockDialog) password prompts
 * positioned clearly above the built-in on-screen keyboard on Xiaomi Pad 6.
 */

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';

import * as LoginManager from 'resource:///org/gnome/shell/misc/loginManager.js';
import {Extension, InjectionManager} from 'resource:///org/gnome/shell/extensions/extension.js';
import {Keyboard, KEYBOARD_ANIMATION_TIME} from 'resource:///org/gnome/shell/ui/keyboard.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as ShellDBus from 'resource:///org/gnome/shell/ui/shellDBus.js';
import {UnlockDialog} from 'resource:///org/gnome/shell/ui/unlockDialog.js';

const DISPLAY_CONFIG_BUS = 'org.gnome.Mutter.DisplayConfig';
const DISPLAY_CONFIG_PATH = '/org/gnome/Mutter/DisplayConfig';
const DPMS_WAKE_GRACE_US = 1_000_000;
const RESUME_WAKE_GRACE_US = 3_000_000;

export default class PipaLockscreenOskExtension extends Extension {
    enable() {
        this._injectionManager = new InjectionManager();
        this._trackedActors = new Map();
        this._trackedDialogs = new Set();
        this._relayoutIdleId = 0;
        this._powerActions = new Set();
        this._powerSaveMode = 0;
        this._wakeGraceUntilUs = 0;
        this._cancellable = new Gio.Cancellable();
        this._displayConfigProxy = null;

        const ext = this;
        this._monitorManager = global.backend?.get_monitor_manager?.() ?? null;
        this._monitorManager?.connectObject(
            'power-save-mode-changed',
            () => this._refreshPowerSaveMode(),
            this
        );

        this._loginManager = LoginManager.getLoginManager();
        this._loginManager?.connectObject(
            'prepare-for-sleep',
            (_mgr, aboutToSuspend) => {
                if (!aboutToSuspend)
                    this._extendWakeGrace(RESUME_WAKE_GRACE_US);
            },
            this
        );

        Gio.DBusProxy.new_for_bus(
            Gio.BusType.SESSION,
            Gio.DBusProxyFlags.NONE,
            null,
            DISPLAY_CONFIG_BUS,
            DISPLAY_CONFIG_PATH,
            DISPLAY_CONFIG_BUS,
            this._cancellable,
            (_obj, res) => {
                try {
                    const proxy = Gio.DBusProxy.new_for_bus_finish(res);
                    if (!this._cancellable || this._cancellable.is_cancelled())
                        return;
                    this._displayConfigProxy = proxy;
                    proxy.connectObject('g-properties-changed', (_p, changed) => {
                        const val = changed.lookup_value('PowerSaveMode', null);
                        if (val)
                            this._onPowerSaveMode(val.deepUnpack());
                    }, this);
                    const initial = proxy.get_cached_property('PowerSaveMode');
                    if (initial)
                        this._onPowerSaveMode(initial.deepUnpack());
                } catch {
                    // DisplayConfig proxy may be unavailable during early teardown
                }
            }
        );

        this._injectionManager.overrideMethod(
            ShellDBus.GnomeShell.prototype,
            '_grabAcceleratorForSender',
            original => function (accelerator, modeFlags, grabFlags, sender) {
                const action = original.call(this, accelerator, modeFlags, grabFlags, sender);
                if (action !== Meta.KeyBindingAction.NONE && accelerator === 'XF86PowerOff')
                    ext._powerActions?.add(action);
                return action;
            }
        );

        this._injectionManager.overrideMethod(
            ShellDBus.GnomeShell.prototype,
            '_ungrabAccelerator',
            original => function (action) {
                const ok = original.call(this, action);
                if (ok)
                    ext._powerActions?.delete(action);
                return ok;
            }
        );

        this._injectionManager.overrideMethod(
            ShellDBus.GnomeShell.prototype,
            '_emitAcceleratorSignal',
            original => function (signal, action, device, timestamp) {
                const isPowerKey =
                    ext._powerActions?.has(action) ||
                    device?.get_device_name?.() === 'pm8941_pwrkey';
                if (isPowerKey && ext._shouldSuppressPowerAction()) {
                    ext._ensureScreenAwake();
                    return;
                }
                return original.call(this, signal, action, device, timestamp);
            }
        );

        this._injectionManager.overrideMethod(
            UnlockDialog.prototype,
            'vfunc_key_press_event',
            original => function (event) {
                const keyval = event.get_key_symbol();
                if (keyval === Clutter.KEY_WakeUp || keyval === Clutter.KEY_PowerOff)
                    return Clutter.EVENT_PROPAGATE;
                return original.call(this, event);
            }
        );

        this._injectionManager.overrideMethod(Keyboard.prototype, '_relayout', original => {
            return function () {
                const isLockOrLogin = ext._isLockOrLoginMode();
                if (isLockOrLogin) {
                    this.add_style_class_name('pipa-lockscreen-keyboard');
                    if (this._suggestions)
                        this._suggestions.visible = this._suggestions.get_n_children() > 0;
                } else {
                    this.remove_style_class_name('pipa-lockscreen-keyboard');
                    if (this._suggestions)
                        this._suggestions.visible = true;
                }

                // Clear explicit height before measuring natural minimum height.
                this.height = -1;
                original.call(this);

                if (isLockOrLogin) {
                    const monitor = Main.layoutManager.keyboardMonitor;
                    if (!monitor)
                        return;

                    this.height = -1;
                    const [minHeight] = this.get_preferred_height(-1);
                    const ratio = monitor.width > monitor.height ? 0.28 : 0.25;
                    const targetHeight = Math.round(monitor.height * ratio);
                    const maxHeight = Math.round(monitor.height * 0.36);
                    this.height = Math.clamp(targetHeight, minHeight, Math.max(minHeight, maxHeight));
                }
            };
        });

        Main.sessionMode.connectObject('updated', () => this._onStateChanged(), this);
        Main.keyboard?.connectObject('visibility-changed', () => this._onStateChanged(), this);
        Main.layoutManager.keyboardBox?.connectObject('notify::height', () => this._queueUpdate(), this);
        Main.layoutManager.connectObject(
            'monitors-changed', () => this._queueUpdate(),
            'startup-complete', () => this._onStateChanged(),
            this
        );

        if (Main.screenShield) {
            Main.screenShield.connectObject(
                'active-changed', () => this._onStateChanged(),
                'lock-screen-shown', () => this._onStateChanged(),
                this
            );
        }

        if (Main.keyboard?.keyboardActor)
            Main.keyboard.keyboardActor._relayout();

        this._queueUpdate();
    }

    disable() {
        if (this._relayoutIdleId) {
            GLib.source_remove(this._relayoutIdleId);
            this._relayoutIdleId = 0;
        }

        if (this._cancellable) {
            this._cancellable.cancel();
            this._cancellable = null;
        }
        this._displayConfigProxy?.disconnectObject(this);
        this._displayConfigProxy = null;
        this._monitorManager?.disconnectObject(this);
        this._monitorManager = null;
        this._loginManager?.disconnectObject(this);
        this._loginManager = null;
        this._powerActions?.clear();
        this._powerActions = null;

        Main.sessionMode.disconnectObject(this);
        Main.keyboard?.disconnectObject(this);
        Main.layoutManager.keyboardBox?.disconnectObject(this);
        Main.layoutManager.disconnectObject(this);
        Main.screenShield?.disconnectObject(this);

        for (const [actor, ids] of this._trackedActors.entries()) {
            for (const id of ids)
                actor.disconnect(id);
            actor.remove_transition('translation-y');
            actor.translation_y = 0;
            delete actor._pipaTargetY;
        }
        this._trackedActors.clear();

        for (const dialog of this._trackedDialogs) {
            dialog.disconnectObject(this);
            dialog.remove_style_class_name('pipa-compact-auth');
        }
        this._trackedDialogs.clear();

        this._injectionManager.clear();
        this._injectionManager = null;

        const kbActor = Main.keyboard?.keyboardActor;
        if (kbActor) {
            kbActor.remove_style_class_name('pipa-lockscreen-keyboard');
            if (kbActor._suggestions)
                kbActor._suggestions.visible = true;
            kbActor.height = -1;
            kbActor._relayout();
        }
    }

    _isLockOrLoginMode() {
        const mode = Main.sessionMode.currentMode;
        return mode === 'gdm' || mode === 'unlock-dialog';
    }

    _onPowerSaveMode(mode) {
        const prev = this._powerSaveMode;
        this._powerSaveMode = mode;
        if (prev !== 0 && mode === 0)
            this._extendWakeGrace(DPMS_WAKE_GRACE_US);
    }

    _extendWakeGrace(graceUs) {
        this._wakeGraceUntilUs = Math.max(
            this._wakeGraceUntilUs,
            GLib.get_monotonic_time() + graceUs
        );
    }

    _refreshPowerSaveMode() {
        const conn = this._displayConfigProxy?.g_connection ?? Gio.DBus.session;
        conn.call(
            DISPLAY_CONFIG_BUS,
            DISPLAY_CONFIG_PATH,
            'org.freedesktop.DBus.Properties',
            'Get',
            new GLib.Variant('(ss)', [DISPLAY_CONFIG_BUS, 'PowerSaveMode']),
            new GLib.VariantType('(v)'),
            Gio.DBusCallFlags.NONE,
            1000,
            this._cancellable,
            (dbusConn, res) => {
                try {
                    const [val] = dbusConn.call_finish(res).deepUnpack();
                    this._onPowerSaveMode(val.deepUnpack());
                } catch {
                    // Ignore transient or cancelled DBus reads
                }
            }
        );
    }

    _shouldSuppressPowerAction() {
        return this._powerSaveMode !== 0 ||
            GLib.get_monotonic_time() < this._wakeGraceUntilUs;
    }

    _ensureScreenAwake() {
        if (this._powerSaveMode !== 0) {
            this._extendWakeGrace(DPMS_WAKE_GRACE_US);
            Gio.DBus.session.call(
                DISPLAY_CONFIG_BUS,
                DISPLAY_CONFIG_PATH,
                'org.freedesktop.DBus.Properties',
                'Set',
                new GLib.Variant('(ssv)', [
                    DISPLAY_CONFIG_BUS,
                    'PowerSaveMode',
                    GLib.Variant.new_int32(0),
                ]),
                null,
                Gio.DBusCallFlags.NONE,
                -1,
                null,
                null
            );
        }
        try {
            Main.screenShield?._wakeUpScreen?.();
        } catch {
            // Ignore if ScreenShield is unavailable
        }
    }

    _onStateChanged() {
        const kbActor = Main.keyboard?.keyboardActor;
        if (kbActor)
            kbActor._relayout();
        this._queueUpdate();
    }

    _queueUpdate() {
        if (this._relayoutIdleId)
            return;
        this._relayoutIdleId = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._relayoutIdleId = 0;
            this._updateDialogPosition();
            return GLib.SOURCE_REMOVE;
        });
    }

    _trackActor(actor) {
        if (!actor || this._trackedActors.has(actor))
            return;

        const ids = [
            actor.connect('notify::allocation', () => this._queueUpdate()),
            actor.connect('notify::visible', () => this._queueUpdate()),
            actor.connect('destroy', () => {
                this._trackedActors.delete(actor);
            }),
        ];
        this._trackedActors.set(actor, ids);
    }

    _animateActorY(actor, targetY) {
        if (!actor)
            return;

        const currentTarget = actor._pipaTargetY ?? 0;
        if (Math.abs(currentTarget - targetY) < 1 && Math.abs(actor.translation_y - targetY) < 1)
            return;

        actor._pipaTargetY = targetY;
        actor.ease({
            translation_y: targetY,
            duration: KEYBOARD_ANIMATION_TIME,
            mode: Clutter.AnimationMode.EASE_OUT_QUAD,
        });
    }

    _updateDialogPosition() {
        const dialog = Main.screenShield?._dialog;
        if (!dialog)
            return;

        if (!this._isLockOrLoginMode()) {
            dialog.remove_style_class_name('pipa-compact-auth');
            for (const actor of [dialog._authPrompt, dialog._userSelectionBox, dialog._stack]) {
                if (actor)
                    this._animateActorY(actor, 0);
            }
            return;
        }

        if (!this._trackedDialogs.has(dialog)) {
            this._trackedDialogs.add(dialog);
            dialog.connectObject('destroy', () => this._trackedDialogs.delete(dialog), this);
        }
        dialog.add_style_class_name('pipa-compact-auth');

        if (dialog._authPrompt)
            this._trackActor(dialog._authPrompt);
        if (dialog._userSelectionBox)
            this._trackActor(dialog._userSelectionBox);
        if (dialog._stack)
            this._trackActor(dialog._stack);
        if (dialog._promptBox)
            this._trackActor(dialog._promptBox);

        let targetActor = null;
        if (dialog._stack) {
            if (dialog._promptBox?.visible)
                targetActor = dialog._stack;
            else
                this._animateActorY(dialog._stack, 0);
        } else if (dialog._authPrompt?.visible) {
            targetActor = dialog._authPrompt;
            if (dialog._userSelectionBox)
                this._animateActorY(dialog._userSelectionBox, 0);
        } else if (dialog._userSelectionBox?.visible) {
            targetActor = dialog._userSelectionBox;
            if (dialog._authPrompt)
                this._animateActorY(dialog._authPrompt, 0);
        }

        if (!targetActor)
            return;

        const kbVisible = Main.keyboard?.visible ?? false;
        const kbActor = Main.keyboard?.keyboardActor;
        const kbH = kbVisible
            ? Math.max(kbActor?.height ?? 0, Main.layoutManager.keyboardBox?.height ?? 0)
            : 0;

        if (!kbVisible || kbH <= 0) {
            this._animateActorY(targetActor, 0);
            return;
        }

        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return;

        const panelBox = Main.layoutManager.panelBox;
        const panelH = (panelBox && panelBox.visible) ? panelBox.height : 0;
        const availTop = panelH + 12;
        const availBottom = monitor.height - kbH - 16;

        const box = targetActor.get_allocation_box();
        const boxH = box.y2 - box.y1;
        if (boxH <= 0)
            return;

        const availH = availBottom - availTop;
        const desiredY1 = Math.max(
            availTop,
            Math.floor(availTop + (availH - boxH) / 2)
        );
        const shift = Math.min(0, desiredY1 - box.y1);
        this._animateActorY(targetActor, shift);
    }
}
