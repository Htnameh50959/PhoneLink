import Adw from 'gi://Adw';
import GLib from 'gi://GLib';
import Gtk from 'gi://Gtk';
import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

import {SHORTCUTS, chosen} from './shortcuts.js';

const POSITIONS = ['left', 'center', 'right'];
const POSITION_LABELS = ['Left side', 'Center, beside the date', 'Right side'];

export default class PhoneLinkPreferences extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        const settings = this.getSettings();
        const page = new Adw.PreferencesPage();
        const group = new Adw.PreferencesGroup({
            title: 'Top bar',
            description: 'Choose where the PhoneLink icon appears.',
        });
        const row = new Adw.ComboRow({
            title: 'Icon position',
            model: Gtk.StringList.new(POSITION_LABELS),
        });

        row.set_selected(Math.max(0, POSITIONS.indexOf(settings.get_string('position'))));
        row.connect('notify::selected', () => {
            settings.set_string('position', POSITIONS[row.get_selected()]);
        });
        group.add(row);
        page.add(group);
        page.add(this._shortcuts(settings));
        window.add(page);
    }

    /** Every shortcut: a switch to show it, and arrows to move the ones that are shown. */
    _shortcuts(settings) {
        const reset = new Gtk.Button({label: 'Reset', valign: Gtk.Align.CENTER, css_classes: ['flat']});
        reset.connect('clicked', () => settings.reset('shortcuts'));
        const group = new Adw.PreferencesGroup({
            title: 'Shortcuts',
            description: 'Choose what the menu shows, and in which order.',
            header_suffix: reset,
        });
        let rows = [];
        const fill = () => {
            rows.forEach(r => group.remove(r));
            const shown = chosen(settings.get_strv('shortcuts'));
            const save = ids => settings.set_strv('shortcuts', ids);
            const rest = SHORTCUTS.map(s => s[0]).filter(id => !shown.includes(id));
            rows = [...shown, ...rest].map(id => {
                const [, title, icon, subtitle] = SHORTCUTS.find(s => s[0] === id);
                const at = shown.indexOf(id);
                const row = new Adw.ActionRow({title: GLib.markup_escape_text(title, -1), subtitle: GLib.markup_escape_text(subtitle, -1)});
                row.add_prefix(new Gtk.Image({icon_name: icon}));
                if (at >= 0) {
                    for (const [name, step, tip] of [['go-up-symbolic', -1, 'Move up'], ['go-down-symbolic', 1, 'Move down']]) {
                        const b = new Gtk.Button({icon_name: name, tooltip_text: tip, valign: Gtk.Align.CENTER,
                            css_classes: ['flat'], sensitive: at + step >= 0 && at + step < shown.length});
                        b.connect('clicked', () => {
                            const ids = [...shown];
                            [ids[at], ids[at + step]] = [ids[at + step], ids[at]];
                            save(ids);
                        });
                        row.add_suffix(b);
                    }
                }
                const toggle = new Gtk.Switch({active: at >= 0, valign: Gtk.Align.CENTER});
                toggle.connect('notify::active', () =>
                    save(toggle.active ? [...shown, id] : shown.filter(other => other !== id)));
                row.add_suffix(toggle);
                row.activatable_widget = toggle;
                group.add(row);
                return row;
            });
        };
        fill();
        const changed = settings.connect('changed::shortcuts', fill);
        group.connect('destroy', () => settings.disconnect(changed));
        return group;
    }
}
