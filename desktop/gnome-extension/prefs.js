import Adw from 'gi://Adw';
import Gtk from 'gi://Gtk';
import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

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
        window.add(page);
    }
}
