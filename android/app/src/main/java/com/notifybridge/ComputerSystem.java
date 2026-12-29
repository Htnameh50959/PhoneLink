package com.notifybridge;

/**
 * What the computer runs, and how the phone fits itself to it: names of keys, shortcuts,
 * help and the setup guide. Only words and buttons: what the computer can do, it says itself.
 * No Android in here: see desktop/tests/test_computer_system.py.
 */
enum ComputerSystem {
    GLEAMOS("gleamos", "GleamOS", "gleamos"),
    GNOME("gnome", "Linux with GNOME (Ubuntu, Debian, Fedora…)", "linux"),
    LINUX("linux", "Other Linux (Mint, KDE, Xfce…)", "linux"),
    WINDOWS("windows", "Windows", "windows");

    /** What the computer calls it in "pc_hello". */
    final String id;
    final String label;
    /** Which guide of assets/setup_guide.json. */
    final String guide;

    ComputerSystem(String id, String label, String guide) {
        this.id = id;
        this.label = label;
        this.guide = guide;
    }

    /** Null when unknown: computers before 1.3.1 don't say. */
    static ComputerSystem of(String id) {
        for (ComputerSystem s : values()) if (s.id.equals(id)) return s;
        return null;
    }

    String shortName() {
        return this == GNOME ? "Linux (GNOME)" : this == LINUX ? "Linux" : label;
    }

    /** What is written on a modifier key there. The names sent to the computer stay the same. */
    String keyLabel(String modifier) {
        switch (modifier) {
            case "Control": return "Ctrl";
            case "Super": return this == WINDOWS ? "⊞ Win" : this == GLEAMOS ? "⌘ Cmd" : "Super";
            case "Alt": return this == GLEAMOS ? "Option" : "Alt";
            default: return modifier;
        }
    }

    /** The modifiers in the order they are used most there. */
    String[] modifiers() {
        return this == GLEAMOS ? new String[]{"Super", "Control", "Alt", "Shift"}
                : new String[]{"Control", "Alt", "Shift", "Super"};
    }

    /** One tap each: label, key, modifiers… */
    String[][] shortcuts() {
        switch (this) {
            case GLEAMOS: return new String[][]{
                    {"Overview", "Up", "Control"}, {"Switch window", "Tab", "Super"},
                    {"Copy", "c", "Super"}, {"Paste", "v", "Super"}, {"Undo", "z", "Super"}, {"Select all", "a", "Super"},
                    {"◧ Left half", "Left", "Control", "Super"}, {"Right half ◨", "Right", "Control", "Super"},
                    {"Full screen", "f", "Control", "Super"}, {"Minimize", "m", "Super"}, {"Quit app", "q", "Super"},
                    {"Screenshot", "3", "Shift", "Super"}, {"Screenshot area", "4", "Shift", "Super"},
                    {"Clipboard history", "v", "Control", "Super"}};
            case WINDOWS: return new String[][]{
                    {"Start", "Super"}, {"Task view", "Tab", "Super"}, {"Switch window", "Tab", "Alt"},
                    {"Copy", "c", "Control"}, {"Paste", "v", "Control"}, {"Undo", "z", "Control"}, {"Select all", "a", "Control"},
                    {"Show desktop", "d", "Super"}, {"◧ Left half", "Left", "Super"}, {"Right half ◨", "Right", "Super"},
                    {"Close window", "F4", "Alt"}, {"Explorer", "e", "Super"}, {"Snip", "s", "Shift", "Super"},
                    {"Clipboard history", "v", "Super"}, {"Emoji", ".", "Super"},
                    {"Task Manager", "Escape", "Control", "Shift"}};
            case GNOME: return new String[][]{
                    {"Overview", "Super"}, {"Apps", "a", "Super"}, {"Switch window", "Tab", "Alt"},
                    {"Copy", "c", "Control"}, {"Paste", "v", "Control"}, {"Undo", "z", "Control"}, {"Select all", "a", "Control"},
                    {"◧ Left half", "Left", "Super"}, {"Right half ◨", "Right", "Super"}, {"Maximize", "Up", "Super"},
                    {"Close window", "F4", "Alt"}, {"Screenshot", "Print"}, {"Terminal", "t", "Control", "Alt"}};
            default: return new String[][]{
                    {"Menu", "Super"}, {"Switch window", "Tab", "Alt"},
                    {"Copy", "c", "Control"}, {"Paste", "v", "Control"}, {"Undo", "z", "Control"}, {"Select all", "a", "Control"},
                    {"◧ Left half", "Left", "Super"}, {"Right half ◨", "Right", "Super"},
                    {"Close window", "F4", "Alt"}, {"Screenshot", "Print"}, {"Terminal", "t", "Control", "Alt"}};
        }
    }

    String commandsFile() {
        return this == WINDOWS ? "%LOCALAPPDATA%\\PhoneLink\\commands.json" : "~/.config/phone-notify/commands.json";
    }

    String terminal() { return this == WINDOWS ? "Windows' Command Prompt" : "A shell"; }

    /** Ctrl-D ends a Linux shell; it means nothing in the Command Prompt. */
    boolean hasCtrlD() { return this != WINDOWS; }

    /** Something to know the first time its screen is opened here, or "". */
    String screenHint() {
        return this == GLEAMOS ? "The first time, click Share on the computer. " : "";
    }

    String slidesHelp() {
        String apps = this == WINDOWS ? "PowerPoint, Google Slides (start it with Ctrl+F5) and PDF viewers"
                : "LibreOffice Impress, Google Slides (start it with Ctrl+F5) and PDF viewers";
        return "Works with " + apps + ".";
    }

    /** Why it may not connect, for the status line. */
    String checkHint() {
        return this == WINDOWS ? "Is PhoneLink in the tray there, and the computer's Bluetooth on?"
                : "Is PhoneLink running there, and the computer's Bluetooth on?";
    }
}
