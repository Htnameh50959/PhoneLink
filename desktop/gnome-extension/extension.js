import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

export default class PhoneLinkExtension extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._indicator = new PanelMenu.Button(0.0, 'PhoneLink', false);
        const content = new St.BoxLayout({style_class: 'panel-status-menu-box'});
        const icon = new St.Icon({
            icon_name: 'phone-symbolic',
            style_class: 'system-status-icon',
        });
        content.add_child(icon);
        content.add_child(new St.Label({
            text: 'PhoneLink',
            y_align: Clutter.ActorAlign.CENTER,
        }));
        this._indicator.add_child(content);
        this._placeIndicator();
        this._positionChangedId = this._settings.connect(
            'changed::position',
            () => this._placeIndicator(),
        );

        this._statusItem = new PopupMenu.PopupMenuItem('Checking phone…');
        this._statusItem.actor.reactive = false;
        this._statusItem.actor.can_focus = false;
        this._indicator.menu.addMenuItem(this._statusItem);
        this._indicator.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._addAction('Phone controls', [
            ['Ring phone', 'ring'],
            ['Stop ringing', 'stop-ring'],
            ['Show phone screen', 'phone-screen'],
            ['Open a link on phone…', 'open-link'],
            ['Previous media track', 'phone-previous'],
            ['Play / pause phone media', 'phone-play-pause'],
            ['Next media track', 'phone-next'],
        ]);
        this._addAction('File transfer', [
            ['Send files to phone…', 'send-files'],
            ['Open received files', 'open-received'],
            ['Cancel active transfer', 'cancel-transfer'],
        ]);
        this._addAction('Notifications and calls', [
            ['Mute notifications for one hour', 'mute'],
            ['Notification rules and history…', 'notification-settings'],
        ]);
        this._addAction('Clipboard sync', [
            ['Clipboard settings…', 'clipboard-settings'],
        ]);
        this._addAction('Computer controls', [
            ['Control and feature settings…', 'feature-settings'],
        ]);
        this._indicator.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._addItem('Open a link on phone…', 'open-link');
        this._addItem('Open PhoneLink', 'open-app');
        this._menuOpenId = this._indicator.menu.connect('open', () => this._refreshStatus());
        this._refreshStatus();
    }

    disable() {
        if (this._settings && this._positionChangedId) {
            this._settings.disconnect(this._positionChangedId);
            this._positionChangedId = null;
        }
        if (this._indicator && this._menuOpenId) {
            this._indicator.menu.disconnect(this._menuOpenId);
            this._menuOpenId = null;
        }
        if (this._indicator) {
            this._indicator.destroy();
            this._indicator = null;
        }
        this._statusItem = null;
        this._settings = null;
    }

    _refreshStatus() {
        this._statusItem.label.text = 'Checking phone…';
        try {
            const process = Gio.Subprocess.new(
                ['/usr/bin/python3', `${this.path}/action.py`, 'status'],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE,
            );
            process.communicate_utf8_async(null, null, (source, result) => {
                try {
                    const [, stdout] = source.communicate_utf8_finish(result);
                    if (!this._statusItem) {
                        return;
                    }
                    this._statusItem.label.text = stdout.trim() || 'Phone status unavailable';
                } catch (error) {
                    if (this._statusItem) {
                        this._statusItem.label.text = 'Phone status unavailable';
                    }
                    logError(error, 'PhoneLink status refresh failed');
                }
            });
        } catch (error) {
            if (this._statusItem) {
                this._statusItem.label.text = 'Phone status unavailable';
            }
            logError(error, 'PhoneLink status refresh failed');
        }
    }

    _placeIndicator() {
        const container = this._indicator.container;
        const parent = container.get_parent();
        if (parent) {
            parent.remove_child(container);
            delete Main.panel.statusArea['phone-link'];
        }
        Main.panel.addToStatusArea(
            'phone-link',
            this._indicator,
            0,
            this._settings.get_string('position'),
        );
    }

    _addItem(label, action) {
        this._indicator.menu.addMenuItem(this._makeItem(label, action));
    }

    _addAction(title, actions) {
        const submenu = new PopupMenu.PopupSubMenuMenuItem(title);
        for (const [label, action] of actions) {
            submenu.menu.addMenuItem(this._makeItem(label, action));
        }
        this._indicator.menu.addMenuItem(submenu);
    }

    _makeItem(label, action) {
        const item = new PopupMenu.PopupMenuItem(label);
        item.connect('activate', () => {
            try {
                GLib.spawn_async(
                    null,
                    ['/usr/bin/python3', `${this.path}/action.py`, action],
                    null,
                    GLib.SpawnFlags.SEARCH_PATH,
                    null,
                );
            } catch (error) {
                logError(error, `PhoneLink action failed: ${action}`);
            }
        });
        return item;
    }
}
