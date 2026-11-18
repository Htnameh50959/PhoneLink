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
        const icon = new St.Icon({
            icon_name: 'phone-symbolic',
            style_class: 'system-status-icon',
        });
        this._indicator.add_child(icon);
        this._placeIndicator();
        this._positionChangedId = this._settings.connect(
            'changed::position',
            () => this._placeIndicator(),
        );

        this._addAction('Phone controls', [
            ['Ring selected phone', 'ring'],
            ['Stop phone ringing', 'stop-ring'],
            ['Show phone screen', 'phone-screen'],
            ['Open a link on phone…', 'open-link'],
            ['Phone media: Previous', 'phone-previous'],
            ['Phone media: Play / Pause', 'phone-play-pause'],
            ['Phone media: Next', 'phone-next'],
        ]);
        this._addAction('File transfer', [
            ['Send files to phone…', 'send-files'],
            ['Open received files', 'open-received'],
            ['Cancel active transfer', 'cancel-transfer'],
        ]);
        this._addAction('Notifications and calls', [
            ['Mute notifications for one hour', 'mute'],
            ['Notification rules and history…', 'open-app'],
        ]);
        this._addAction('Clipboard sync', [
            ['Clipboard settings…', 'open-app'],
        ]);
        this._addAction('Computer controls', [
            ['Control and feature settings…', 'open-app'],
        ]);
        this._indicator.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._addItem('Open PhoneLink', 'open-app');
    }

    disable() {
        if (this._settings && this._positionChangedId) {
            this._settings.disconnect(this._positionChangedId);
            this._positionChangedId = null;
        }
        if (this._indicator) {
            this._indicator.destroy();
            this._indicator = null;
        }
        this._settings = null;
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

    _addAction(title, actions) {
        const submenu = new PopupMenu.PopupSubMenuMenuItem(title);
        for (const [label, action] of actions) {
            submenu.menu.addMenuItem(this._makeItem(label, action));
        }
        this._indicator.menu.addMenuItem(submenu);
    }

    _addItem(label, action) {
        this._indicator.menu.addMenuItem(this._makeItem(label, action));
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
