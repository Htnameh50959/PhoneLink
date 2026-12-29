import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import {SHORTCUTS, chosen} from './shortcuts.js';

// The PhoneLink top-bar menu: a quick panel for the connected phone.
//
//   top bar      phone icon + battery (dimmed while no phone is connected)
//   phone card   name, battery, link quality; open the app / reconnect
//   call         "Mom is calling" with Decline / Answer, then Hang up
//   tiles        the shortcuts chosen in Preferences (shortcuts.js)
//   media        the phone's previous / play-pause / next
//
// Status and buttons talk to the receiver's control socket directly; file
// pickers, link entry and settings changes go through action.py.

// What still works without a connected phone.
const OFFLINE_OK = new Set(['received', 'mute', 'calls', 'remote-pc', 'alerts']);
// Shortcuts that open a page of the PhoneLink window.
const PAGES = {
    'calls': 'calls', 'webcam': 'camera', 'phone-files': 'files', 'gallery': 'gallery',
    'second-screen': 'extension', 'remote-pc': 'remote', 'alerts': 'notifications',
};
const HOTSPOT_S = 25;   // how long to wait for the phone to say how it went
// What the menu keeps on the lock screen: nothing that opens a window (it can't
// show over the lock screen) or sends this computer's files or clipboard.
const LOCKED_OK = new Set(['ring', 'mute']);
const RING_S = 30;   // how long "Find phone" stays lit (the phone stops by itself too)

export default class PhoneLinkExtension extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._status = null;     // receiver status, or null when it isn't running
        this._calls = [];
        this._ringingUntil = 0;
        this._hotspotWanted = null;     // {on, until} while the phone is switching it

        this._indicator = new PanelMenu.Button(0.0, 'PhoneLink', false);
        const panelBox = new St.BoxLayout({style_class: 'panel-status-menu-box pl-panel'});
        this._panelIcon = new St.Icon({icon_name: 'phone-symbolic', style_class: 'system-status-icon'});
        this._panelLabel = new St.Label({text: '', y_align: Clutter.ActorAlign.CENTER, style_class: 'pl-panel-label'});
        panelBox.add_child(this._panelIcon);
        panelBox.add_child(this._panelLabel);
        this._indicator.add_child(panelBox);
        this._placeIndicator();
        this._positionChangedId = this._settings.connect('changed::position', () => this._placeIndicator());

        this._buildMenu();
        this._shortcutsChangedId = this._settings.connect('changed::shortcuts', () => {
            this._fillGrid();
            this._render();
        });
        this._menuOpenId = this._indicator.menu.connect('open-state-changed', (_m, open) => {
            this._fastPoll(open);
            if (open)
                this._refresh();
        });

        this._startWatchers();
        // "session-modes" keeps the extension on while the screen is locked, so the
        // phone's call, Find phone, mute and media stay in the top bar there.
        this._sessionModeId = Main.sessionMode.connect('updated', () => {
            this._indicator?.menu.close();
            this._render();
        });
        this._refresh();
        this._panelTimer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 15, () => {
            this._refresh();
            return GLib.SOURCE_CONTINUE;
        });
    }

    disable() {
        if (this._sessionModeId) {
            Main.sessionMode.disconnect(this._sessionModeId);
            this._sessionModeId = null;
        }
        this._stopWatchers();
        this._fastPoll(false);
        if (this._panelTimer) {
            GLib.source_remove(this._panelTimer);
            this._panelTimer = null;
        }
        if (this._settings && this._positionChangedId) {
            this._settings.disconnect(this._positionChangedId);
            this._positionChangedId = null;
        }
        if (this._settings && this._shortcutsChangedId) {
            this._settings.disconnect(this._shortcutsChangedId);
            this._shortcutsChangedId = null;
        }
        if (this._indicator && this._menuOpenId) {
            this._indicator.menu.disconnect(this._menuOpenId);
            this._menuOpenId = null;
        }
        this._indicator?.destroy();
        this._indicator = null;
        this._tiles = null;
        this._grid = null;
        this._settings = null;
    }

    // ---------------------------------------------------------------- menu --
    _buildMenu() {
        const menu = this._indicator.menu;
        menu.box.add_style_class_name('pl-menu');

        // Phone card
        const card = this._section('pl-card');
        this._cardIcon = new St.Icon({icon_name: 'phone-symbolic', style_class: 'pl-card-icon'});
        const cardIconBox = this._cardIconBox = new St.Bin({style_class: 'pl-card-icon-box', child: this._cardIcon,
            y_align: Clutter.ActorAlign.CENTER});
        const text = new St.BoxLayout({vertical: true, x_expand: true, y_align: Clutter.ActorAlign.CENTER});
        this._cardTitle = new St.Label({text: 'PhoneLink', style_class: 'pl-card-title'});
        this._cardSubtitle = new St.Label({text: 'Checking…', style_class: 'pl-card-subtitle'});
        text.add_child(this._cardTitle);
        text.add_child(this._cardSubtitle);
        this._cardButton = this._pillButton('Open', () => this._action('page:home'));
        card.box.add_child(cardIconBox);
        card.box.add_child(text);
        card.box.add_child(this._cardButton);
        menu.addMenuItem(card.item);

        // Call in progress
        this._call = this._section('pl-call');
        const callText = new St.BoxLayout({vertical: true, x_expand: true, y_align: Clutter.ActorAlign.CENTER});
        this._callTitle = new St.Label({text: '', style_class: 'pl-call-title'});
        this._callSubtitle = new St.Label({text: '', style_class: 'pl-card-subtitle'});
        callText.add_child(this._callTitle);
        callText.add_child(this._callSubtitle);
        this._call.box.add_child(callText);
        this._callButtons = new St.BoxLayout({style_class: 'pl-call-buttons', y_align: Clutter.ActorAlign.CENTER});
        this._call.box.add_child(this._callButtons);
        this._call.item.visible = false;
        menu.addMenuItem(this._call.item);

        // Tiles, four to a row
        const grid = this._section('pl-grid');
        grid.box.vertical = true;
        this._grid = grid;
        this._fillGrid();
        menu.addMenuItem(grid.item);

        // Phone media
        const media = this._section('pl-media');
        media.box.add_child(new St.Label({text: 'Phone media', style_class: 'pl-media-label', x_expand: true,
            y_align: Clutter.ActorAlign.CENTER}));
        for (const [action, icon] of [['previous', 'media-skip-backward-symbolic'],
            ['play_pause', 'media-playback-start-symbolic'], ['next', 'media-skip-forward-symbolic']]) {
            const b = new St.Button({style_class: 'pl-round-button', can_focus: true,
                child: new St.Icon({icon_name: icon, icon_size: 16})});
            b.connect('clicked', () => this._request({cmd: 'phone_media', action}).then(r => this._failed(r)));
            media.box.add_child(b);
        }
        this._mediaItem = media.item;
        menu.addMenuItem(media.item);

        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        const edit = new PopupMenu.PopupImageMenuItem('Edit shortcuts', 'document-edit-symbolic');
        edit.add_style_class_name('pl-settings');
        edit.connect('activate', () => this.openPreferences());
        menu.addMenuItem(edit);
        this._editItem = edit;

        const settings = new PopupMenu.PopupImageMenuItem('PhoneLink settings', 'emblem-system-symbolic');
        settings.add_style_class_name('pl-settings');
        settings.connect('activate', () => this._action('page:settings'));
        menu.addMenuItem(settings);
        this._settingsItem = settings;
    }

    _fillGrid() {
        this._grid.box.destroy_all_children();
        this._tiles = {};
        const ids = chosen(this._settings.get_strv('shortcuts'));
        let row = null;
        ids.forEach((id, i) => {
            if (i % 4 === 0) {
                row = new St.BoxLayout({style_class: 'pl-grid-row', x_expand: true});
                this._grid.box.add_child(row);
            }
            const [, label, icon] = SHORTCUTS.find(s => s[0] === id);
            row.add_child(this._tile(id, label, icon));
        });
        // Empty places keep a short last row as wide as the others
        for (let i = ids.length; i % 4; i++)
            row.add_child(new St.Bin({style_class: 'pl-tile', x_expand: true}));
    }

    // A menu row that holds our own widgets rather than one text label.
    _section(styleClass) {
        const item = new PopupMenu.PopupBaseMenuItem({reactive: false, can_focus: false});
        item.add_style_class_name('pl-item');
        const box = new St.BoxLayout({style_class: styleClass, x_expand: true});
        item.add_child(box);
        return {item, box};
    }

    _pillButton(label, onClick, extra = '') {
        const b = new St.Button({label, style_class: `pl-pill ${extra}`.trim(), can_focus: true,
            y_align: Clutter.ActorAlign.CENTER});
        b.connect('clicked', () => onClick());
        return b;
    }

    _tile(id, label, icon) {
        const box = new St.BoxLayout({vertical: true, x_expand: true});
        const iconBin = new St.Bin({style_class: 'pl-tile-icon', x_align: Clutter.ActorAlign.CENTER,
            child: new St.Icon({icon_name: icon, icon_size: 18})});
        box.add_child(iconBin);
        box.add_child(new St.Label({text: label, style_class: 'pl-tile-label', x_align: Clutter.ActorAlign.CENTER}));
        const button = new St.Button({style_class: `pl-tile pl-tile-${id}`, child: box, can_focus: true, x_expand: true});
        button.connect('clicked', () => this._onTile(id));
        this._tiles[id] = button;
        return button;
    }

    // -------------------------------------------------------------- actions --
    _onTile(id) {
        const close = () => this._indicator.menu.close();
        if (PAGES[id]) {
            close();
            this._action(`page:${PAGES[id]}`);
            return;
        }
        switch (id) {
        case 'ring':
            if (this._ringing()) {
                this._ringingUntil = 0;
                this._request({cmd: 'stop_ring'}).then(r => this._failed(r));
            } else {
                this._ringingUntil = GLib.get_monotonic_time() / 1e6 + RING_S;
                this._request({cmd: 'ring'}).then(r => this._failed(r));
            }
            this._render();
            break;
        case 'mirror':
            close();
            this._request({cmd: 'phone_screen'}).then(r => this._failed(r));
            break;
        case 'send-files':
            close();
            this._action('send-files');
            break;
        case 'hotspot': {
            const on = !this._hotspot();
            this._hotspotWanted = {on, since: Date.now() / 1000, until: GLib.get_monotonic_time() / 1e6 + HOTSPOT_S};
            this._request({cmd: 'hotspot', on}).then(r => {
                if (this._failed(r)) {
                    this._hotspotWanted = null;
                    this._render();
                }
            });
            this._render();
            break;
        }
        case 'share-mouse':
            close();
            this._request({cmd: 'collab_enter'}).then(r => this._failed(r));
            break;
        case 'open-link':
            close();
            this._action('open-link');
            break;
        case 'clipboard':
            St.Clipboard.get_default().get_text(St.ClipboardType.CLIPBOARD, (_c, clip) => {
                if (!clip) {
                    Main.notify('PhoneLink', 'The clipboard has no text to send');
                    return;
                }
                this._request({cmd: 'clipboard', text: clip.slice(0, 100000)}).then(r => {
                    if (!this._failed(r))
                        Main.notify('PhoneLink', 'Clipboard sent to your phone');
                });
            });
            close();
            break;
        case 'continue':
            close();
            this._continue(null);
            break;
        case 'mute':
            this._muteOverride = !this._muted();
            this._action(this._muteOverride ? 'mute' : 'unmute');
            this._render();
            break;
        case 'received':
            close();
            this._action('open-received');
            break;
        }
    }

    _callAction(call, action) {
        this._request({cmd: 'call_action', phone: call.phone, key: call.key, action})
            .then(r => {
                this._failed(r);
                this._refresh();
            });
    }

    // Runs action.py for what needs a dialog or a settings change.
    _action(action) {
        if (this._locked() && action !== 'mute' && action !== 'unmute')
            return;   // its window would open behind the lock screen
        try {
            GLib.spawn_async(null, ['/usr/bin/python3', `${this.path}/action.py`, action], null,
                GLib.SpawnFlags.SEARCH_PATH, null);
        } catch (error) {
            logError(error, `PhoneLink action failed: ${action}`);
        }
    }

    // A failed receiver request becomes a notification; returns true when it failed.
    _failed(reply) {
        if (reply && reply.ok)
            return false;
        Main.notify('PhoneLink', reply?.error ?? "PhoneLink isn't running");
        return true;
    }

    // --------------------------------------------------------------- status --
    async _refresh() {
        const [status, calls] = await Promise.all([
            this._request({cmd: 'status'}), this._request({cmd: 'calls'})]);
        if (!this._indicator)
            return;
        this._status = status && status.ok ? status : null;
        this._calls = calls && calls.ok ? calls.calls ?? [] : [];
        // Stopped on the phone, or rung from somewhere else: the tile follows.
        const ringing = this._phone()?.ringing;
        if (ringing === false)
            this._ringingUntil = 0;
        else if (ringing && !this._ringing())
            this._ringingUntil = GLib.get_monotonic_time() / 1e6 + 5;
        this._render();
    }

    _fastPoll(on) {
        if (this._fastTimer) {
            GLib.source_remove(this._fastTimer);
            this._fastTimer = null;
        }
        if (on) {
            this._fastTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 1500, () => {
                this._refresh();
                return GLib.SOURCE_CONTINUE;
            });
        }
    }

    _phone() {
        const phones = this._status?.phones ?? [];
        return phones.find(p => p.link) ?? phones[0] ?? null;
    }

    _ringing() {
        return GLib.get_monotonic_time() / 1e6 < this._ringingUntil;
    }

    _hotspot() {
        return !!this._phone()?.status?.hotspot;
    }

    /** Still waiting for the phone to switch it. */
    _hotspotBusy() {
        const wanted = this._hotspotWanted;
        // Couldn't: the phone's owner may still press the switch there, but don't keep the button waiting
        const failed = wanted && Number(this._phone()?.status?.hotspot_failed_at ?? 0) >= wanted.since;
        if (wanted && (failed || this._hotspot() === wanted.on || GLib.get_monotonic_time() / 1e6 > wanted.until))
            this._hotspotWanted = null;
        return !!this._hotspotWanted;
    }

    _muted() {
        if (this._muteOverride !== undefined)
            return this._muteOverride;
        return Date.now() / 1000 < Number(this._conf?.mute_until ?? 0);
    }

    _render() {
        if (!this._indicator)
            return;
        const phone = this._phone();
        const report = phone?.status ?? {};
        const battery = Number.isFinite(Number(report.battery)) && report.battery !== null &&
            report.battery !== '' ? Math.round(Number(report.battery)) : null;

        // top bar
        this._panelLabel.text = phone && battery !== null ? `${battery}%` : '';
        this._panelLabel.visible = !!this._panelLabel.text;
        this._toggleClass(this._panelLabel, 'pl-charging', !!report.charging);
        this._toggleClass(this._panelLabel, 'pl-low', !report.charging && battery !== null && battery <= 20);
        this._indicator.opacity = phone ? 255 : 150;

        // phone card
        if (!this._status) {
            this._cardTitle.text = 'PhoneLink';
            this._cardSubtitle.text = "The receiver isn't running";
            this._setCardButton('Open', () => this._action('page:home'));
        } else if (!phone) {
            this._cardTitle.text = 'No phone connected';
            this._cardSubtitle.text = 'Open PhoneLink on your phone, or pair one';
            this._setCardButton('Connect', () => {
                this._action('page:devices');
                this._indicator.menu.close();
            });
        } else {
            this._cardTitle.text = phone.name || 'Phone';
            const parts = [];
            parts.push({internet: 'Internet', wifi: 'Wi-Fi'}[phone.route] ?? 'Bluetooth');
            if (battery !== null)
                parts.push(`${battery}%${report.charging ? ' · charging' : ''}`);
            const quality = phone.link?.quality?.label;
            if (quality)
                parts.push(`${quality.toLowerCase()} link`);
            this._cardSubtitle.text = parts.join('  ·  ');
            this._setCardButton('Open', () => {
                this._action('page:home');
                this._indicator.menu.close();
            });
        }
        this._cardIcon.icon_name = phone ? 'phone-symbolic' : 'phone-disabled-symbolic';
        this._toggleClass(this._cardIconBox, 'pl-off', !phone);

        // call
        const call = this._calls.find(c => c.state === 'ringing') ?? this._calls[0];
        this._call.item.visible = !!call;
        this._callButtons.destroy_all_children();
        if (call) {
            const ringing = call.state === 'ringing';
            this._callTitle.text = ringing ? `${call.name} is calling` : `On a call with ${call.name}`;
            this._callSubtitle.text = [call.detail, call.app].filter(Boolean).join(' · ');
            if (ringing) {
                if (call.can_silence && !call.silenced)
                    this._callButtons.add_child(this._roundCall('audio-volume-muted-symbolic', 'pl-call-soft',
                        () => this._callAction(call, 'silence')));
                this._callButtons.add_child(this._roundCall('call-stop-symbolic', 'pl-call-decline',
                    () => this._callAction(call, 'decline')));
                if (call.can_answer !== false)
                    this._callButtons.add_child(this._roundCall('call-start-symbolic', 'pl-call-answer',
                        () => this._callAction(call, 'answer')));
            } else {
                this._callButtons.add_child(this._roundCall('call-stop-symbolic', 'pl-call-decline',
                    () => this._callAction(call, 'hangup')));
            }
        }

        const locked = this._locked();
        this._cardButton.visible = !locked;
        this._settingsItem.visible = !locked;
        this._editItem.visible = !locked;

        // tiles
        for (const [id, button] of Object.entries(this._tiles)) {
            button.visible = !locked || LOCKED_OK.has(id);
            const usable = (!!phone || OFFLINE_OK.has(id)) && !(id === 'hotspot' && this._hotspotBusy());
            button.reactive = usable;
            button.opacity = usable ? 255 : 110;
            const active = (id === 'ring' && this._ringing()) || (id === 'mute' && this._muted()) ||
                (id === 'hotspot' && this._hotspot());
            if (active)
                button.add_style_pseudo_class('checked');
            else
                button.remove_style_pseudo_class('checked');
        }
        const label = (id, text) => {
            const tile = this._tiles[id];
            if (tile)
                tile.child.get_last_child().text = text;
        };
        label('ring', this._ringing() ? 'Stop ringing' : 'Find phone');
        label('mute', this._muted() ? 'Muted 1 h' : 'Mute alerts');
        label('hotspot', this._hotspotBusy() ? 'Switching…' : this._hotspot() ? 'Turn off hotspot' : 'Turn on hotspot');
        const shown = Object.keys(this._tiles);
        this._grid.item.visible = shown.some(id => !locked || LOCKED_OK.has(id));
        this._mediaItem.visible = !!phone;
    }

    _locked() {
        return Main.sessionMode.isLocked;
    }

    _toggleClass(actor, name, on) {
        if (on)
            actor.add_style_class_name(name);
        else
            actor.remove_style_class_name(name);
    }

    _setCardButton(label, onClick) {
        this._cardButton.label = label;
        if (this._cardButtonId)
            this._cardButton.disconnect(this._cardButtonId);
        this._cardButtonId = this._cardButton.connect('clicked', () => onClick());
    }

    _roundCall(icon, styleClass, onClick) {
        const b = new St.Button({style_class: `pl-call-button ${styleClass}`, can_focus: true,
            child: new St.Icon({icon_name: icon, icon_size: 18})});
        b.connect('clicked', () => onClick());
        return b;
    }

    // --------------------------------------------------------------- socket --
    // One JSON request to the receiver; resolves to its reply, or null.
    _request(message) {
        return new Promise(resolve => {
            const path = GLib.build_filenamev([GLib.get_user_runtime_dir(), 'phone-notify.sock']);
            const cancellable = new Gio.Cancellable();
            const timeout = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 4000, () => {
                cancellable.cancel();
                return GLib.SOURCE_REMOVE;
            });
            const done = reply => {
                GLib.source_remove(timeout);
                resolve(reply);
            };
            const client = new Gio.SocketClient();
            client.connect_async(Gio.UnixSocketAddress.new(path), cancellable, (source, result) => {
                let connection;
                try {
                    connection = source.connect_finish(result);
                } catch (error) {
                    done(null);
                    return;
                }
                const bytes = new TextEncoder().encode(`${JSON.stringify(message)}\n`);
                connection.get_output_stream().write_bytes_async(new GLib.Bytes(bytes),
                    GLib.PRIORITY_DEFAULT, cancellable, (stream, written) => {
                        try {
                            stream.write_bytes_finish(written);
                        } catch (error) {
                            connection.close_async(GLib.PRIORITY_DEFAULT, null, null);
                            done(null);
                            return;
                        }
                        const input = new Gio.DataInputStream({base_stream: connection.get_input_stream()});
                        input.read_line_async(GLib.PRIORITY_DEFAULT, cancellable, (s, r) => {
                            let reply = null;
                            try {
                                const [line] = s.read_line_finish_utf8(r);
                                reply = line ? JSON.parse(line) : null;
                            } catch (error) {
                                reply = null;
                            }
                            connection.close_async(GLib.PRIORITY_DEFAULT, null, null);
                            done(reply);
                        });
                    });
            });
        });
    }

    _send(message) {
        this._request(message);
    }

    // ------------------------------------------------------------ watchers --
    // Only the Shell can read the clipboard and the pointer position on
    // Wayland, so these two live here and report to the receiver's socket.
    // Both obey ~/.config/phone-notify/settings.json:
    //   clipboard_auto_sync    send each new desktop copy to the phone
    //   collab.edge / .side    pushing the pointer past that screen edge
    //                          moves mouse and keyboard to the phone
    _startWatchers() {
        this._conf = {};
        this._lastClip = null;
        this._edgeSince = 0;
        this._edgeCooldown = 0;
        this._readConf();
        this._confTimer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 5, () => {
            this._readConf();
            return GLib.SOURCE_CONTINUE;
        });
        this._clipTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 1000, () => {
            this._pollClipboard();
            return GLib.SOURCE_CONTINUE;
        });
        this._edgeTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 100, () => {
            this._pollEdge();
            return GLib.SOURCE_CONTINUE;
        });
        Main.wm.addKeybinding('collab-shortcut', this._settings, Meta.KeyBindingFlags.NONE,
            Shell.ActionMode.NORMAL, () => this._send({cmd: 'collab_enter'}));
        Main.wm.addKeybinding('continue-shortcut', this._settings, Meta.KeyBindingFlags.NONE,
            Shell.ActionMode.NORMAL, () => {
                // what is selected, or else what is copied
                St.Clipboard.get_default().get_text(St.ClipboardType.PRIMARY, (_c, text) =>
                    this._continue(text?.trim() ? text.slice(0, 100000) : null));
            });
    }

    _stopWatchers() {
        for (const name of ['_confTimer', '_clipTimer', '_edgeTimer']) {
            if (this[name]) {
                GLib.source_remove(this[name]);
                this[name] = null;
            }
        }
        Main.wm.removeKeybinding('collab-shortcut');
        Main.wm.removeKeybinding('continue-shortcut');
    }

    _continue(text) {
        this._request(text ? {cmd: 'continue', text} : {cmd: 'continue'}).then(r => Main.notify('PhoneLink',
            r?.ok ? `Continued on your phone: ${r.sent}` : r?.error || 'The phone is not connected'));
    }

    _readConf() {
        try {
            const path = GLib.build_filenamev([GLib.get_user_config_dir(), 'phone-notify', 'settings.json']);
            const [ok, bytes] = GLib.file_get_contents(path);
            if (ok)
                this._conf = JSON.parse(new TextDecoder().decode(bytes));
        } catch (error) {
            this._conf = {};
        }
        this._muteOverride = undefined;   // the file now says what the tile set
    }

    _pollClipboard() {
        if (this._locked())
            return;   // nothing new is copied here while locked
        if (!this._conf.clipboard_auto_sync) {
            this._lastClip = null;
            return;
        }
        St.Clipboard.get_default().get_text(St.ClipboardType.CLIPBOARD, (_clipboard, text) => {
            if (!text || text === this._lastClip)
                return;
            const first = this._lastClip === null;
            this._lastClip = text;
            if (!first)   // the copy that was there when sync was switched on is not sent
                this._send({cmd: 'clipboard_pc', text: text.slice(0, 100000)});
        });
    }

    _pollEdge() {
        const collab = this._conf.collab || {};
        if (!collab.edge || this._locked())
            return;
        const now = GLib.get_monotonic_time() / 1000;
        if (now < this._edgeCooldown)
            return;
        const [x, y] = global.get_pointer();
        const monitors = Main.layoutManager.monitors;
        if (!monitors.length)
            return;
        const left = Math.min(...monitors.map(m => m.x));
        const right = Math.max(...monitors.map(m => m.x + m.width)) - 1;
        const atEdge = collab.side === 'left' ? x <= left : x >= right;
        if (!atEdge) {
            this._edgeSince = 0;
            return;
        }
        if (!this._edgeSince) {
            this._edgeSince = now;
            return;
        }
        if (now - this._edgeSince >= 300) {   // pushed against the edge, not just passing by
            const monitor = monitors.find(m => y >= m.y && y < m.y + m.height) || monitors[0];
            this._send({cmd: 'collab_enter', y: (y - monitor.y) / monitor.height});
            this._edgeSince = 0;
            this._edgeCooldown = now + 3000;
        }
    }

    _placeIndicator() {
        const container = this._indicator.container;
        const parent = container.get_parent();
        if (parent) {
            parent.remove_child(container);
            delete Main.panel.statusArea['phone-link'];
        }
        Main.panel.addToStatusArea('phone-link', this._indicator, 0, this._settings.get_string('position'));
    }
}
