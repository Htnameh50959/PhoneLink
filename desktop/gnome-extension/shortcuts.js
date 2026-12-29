// The shortcuts the PhoneLink menu can show. Which ones, and in what order, is the
// "shortcuts" setting, edited in the extension's Preferences.
export const SHORTCUTS = [
    // [id, label, icon, what it does]
    ['ring', 'Find phone', 'find-location-symbolic', 'Rings the phone, even on silent'],
    ['hotspot', 'Turn on hotspot', 'network-wireless-hotspot-symbolic', "Turns the phone's mobile hotspot on or off"],
    ['mirror', 'Mirror', 'phone-symbolic', "Shows the phone's screen here"],
    ['send-files', 'Send files', 'document-send-symbolic', 'Pick files to send to the phone'],
    ['calls', 'Calls', 'call-start-symbolic', 'Answer, reply or dial'],
    ['share-mouse', 'Share mouse', 'input-mouse-symbolic', "This computer's mouse and keyboard control the phone"],
    ['webcam', 'Camera & Mic', 'camera-web-symbolic', 'The phone as camera and microphone in Zoom, Meet and more'],
    ['phone-files', 'Phone files', 'folder-remote-symbolic', 'Browse the files on the phone'],
    ['open-link', 'Open link', 'web-browser-symbolic', 'Opens a web page on the phone'],
    ['clipboard', 'Clipboard', 'edit-paste-symbolic', "Sends this computer's clipboard to the phone"],
    ['continue', 'Continue', 'mail-send-symbolic', 'Continues the copied link, text, picture or files on the phone'],
    ['mute', 'Mute alerts', 'notifications-disabled-symbolic', 'No phone notifications here for an hour'],
    ['received', 'Received', 'folder-download-symbolic', 'Files the phone has sent'],
    ['gallery', 'Gallery', 'image-x-generic-symbolic', 'Photos on the phone'],
    ['second-screen', 'Second screen', 'video-joined-displays-symbolic', 'Use the phone as another display'],
    ['remote-pc', 'Remote PC', 'computer-symbolic', 'What the phone may control here'],
    ['alerts', 'Alerts', 'preferences-system-notifications-symbolic', 'Notifications from the phone'],
];

/** The chosen ids that exist, each once. */
export function chosen(ids) {
    const known = new Set(SHORTCUTS.map(s => s[0]));
    return [...new Set(ids)].filter(id => known.has(id));
}
