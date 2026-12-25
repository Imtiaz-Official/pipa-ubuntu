/* manualOrientationMenuToggle.js
* Copyright (C) 2024 shyzus
*
* This program is free software: you can redistribute it and/or modify
* it under the terms of the GNU General Public License as published by
* the Free Software Foundation, either version 3 of the License, or
* (at your option) any later version.
*
* This program is distributed in the hope that it will be useful,
* but WITHOUT ANY WARRANTY; without even the implied warranty of
* MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
* GNU General Public License for more details.
*
* You should have received a copy of the GNU General Public License
* along with this program.  If not, see <https://www.gnu.org/licenses/>.
*/

import Gio from 'gi://Gio';
import GObject from 'gi://GObject';

import { QuickMenuToggle } from 'resource:///org/gnome/shell/ui/quickSettings.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import * as Rotator from './rotator.js';

export const ManualOrientationMenuToggle = GObject.registerClass(
class ManualOrientationMenuToggle extends QuickMenuToggle {
    constructor(ext) {
      const _ = ext.gettext.bind(ext);

      super({
        title: _('Rotate'),
        iconName: 'object-rotate-left-symbolic',
        menuEnabled: true,
        toggleMode: false,
      });

      this._ext = ext;
      this._ = _;
      this._currentTransform = 0;

      this.menu.setHeader('object-rotate-left-symbolic', _('Screen Rotate'));

      this._section = new PopupMenu.PopupMenuSection();
      this.menu.addMenuItem(this._section);

      this.landscapeItem = new PopupMenu.PopupMenuItem(_('Landscape'), {
        reactive: true,
        can_focus: true,
      });

      this.portraitLeftItem = new PopupMenu.PopupMenuItem(_('Portrait Left'), {
        reactive: true,
        can_focus: true,
      });

      this.landscapeFlipItem = new PopupMenu.PopupMenuItem(_('Landscape Flipped'), {
        reactive: true,
        can_focus: true,
      });

      this.portraitRightItem = new PopupMenu.PopupMenuItem(_('Portrait Right'), {
        reactive: true,
        can_focus: true,
      });

      this._itemsByTransform = new Map([
        [0, { item: this.landscapeItem, label: _('Landscape') }],
        [1, { item: this.portraitLeftItem, label: _('Portrait Left') }],
        [2, { item: this.landscapeFlipItem, label: _('Landscape Flipped') }],
        [3, { item: this.portraitRightItem, label: _('Portrait Right') }],
      ]);

      for (const [transform, entry] of this._itemsByTransform) {
        entry.item.connect('activate', () => {
          this.syncTransform(transform);
          ext.set_manual_transform(transform);
        });
        this._section.addMenuItem(entry.item);
      }

      this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
      const settingsItem = new PopupMenu.PopupMenuItem(_('Extension Settings'));
      settingsItem.connect('activate', () => ext.openPreferences());
      this.menu.addMenuItem(settingsItem);

      this._clickedId = this.connect('clicked', () => {
        const nextTransform = (this._currentTransform === 1 || this._currentTransform === 3) ? 0 : 1;
        this.syncTransform(nextTransform);
        ext.set_manual_transform(nextTransform);
      });

      this._menuOpenId = this.menu.connect('open-state-changed', (_menu, isOpen) => {
        if (isOpen)
          this.refreshFromDisplayConfig();
      });

      this._monitorsChangedId = Gio.DBus.session.signal_subscribe(
        'org.gnome.Mutter.DisplayConfig',
        'org.gnome.Mutter.DisplayConfig',
        'MonitorsChanged',
        '/org/gnome/Mutter/DisplayConfig',
        null,
        Gio.DBusSignalFlags.NONE,
        () => this.refreshFromDisplayConfig()
      );

      this.refreshFromDisplayConfig();
    }

    syncTransform(transform) {
      const normalized = ((transform % 4) + 4) % 4;
      this._currentTransform = normalized;
      this.checked = normalized === 1 || normalized === 3;
      const entry = this._itemsByTransform.get(normalized);
      this.subtitle = entry ? entry.label : '';
      for (const [t, e] of this._itemsByTransform) {
        e.item.setOrnament(t === normalized ? PopupMenu.Ornament.CHECK : PopupMenu.Ornament.HIDDEN);
      }
    }

    refreshFromDisplayConfig() {
      Rotator.get_state().then(state => {
        let targetMonitor = state.builtin_monitor;
        if (!targetMonitor && state.monitors.length > 0)
          targetMonitor = state.monitors[0];
        if (!targetMonitor)
          return;
        const lm = state.get_logical_monitor_for(targetMonitor.connector);
        if (lm !== null && lm !== undefined)
          this.syncTransform(lm.transform);
      }).catch(() => {});
    }

    destroy() {
      if (this._monitorsChangedId) {
        Gio.DBus.session.signal_unsubscribe(this._monitorsChangedId);
        this._monitorsChangedId = 0;
      }
      if (this._clickedId) {
        this.disconnect(this._clickedId);
        this._clickedId = 0;
      }
      if (this._menuOpenId && this.menu) {
        this.menu.disconnect(this._menuOpenId);
        this._menuOpenId = 0;
      }
      super.destroy();
    }
});
