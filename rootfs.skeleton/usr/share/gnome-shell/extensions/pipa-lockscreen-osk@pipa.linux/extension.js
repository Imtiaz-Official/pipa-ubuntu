/* extension.js
 * Keeps GNOME login (GDM) and lock screen (UnlockDialog) password prompts
 * positioned clearly above the built-in on-screen keyboard on Xiaomi Pad 6.
 */

import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';

import {Extension, InjectionManager} from 'resource:///org/gnome/shell/extensions/extension.js';
import {Keyboard, KEYBOARD_ANIMATION_TIME} from 'resource:///org/gnome/shell/ui/keyboard.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

export default class PipaLockscreenOskExtension extends Extension {
    enable() {
        this._injectionManager = new InjectionManager();
        this._trackedActors = new Map();
        this._trackedDialogs = new Set();
        this._relayoutIdleId = 0;

        const ext = this;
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
