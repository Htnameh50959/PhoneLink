package com.notifybridge;

import android.app.PendingIntent;
import android.content.Intent;
import android.os.Build;
import android.service.quicksettings.Tile;
import android.service.quicksettings.TileService;
import android.widget.Toast;

/** Quick Settings tiles for the computer: lock it, send it the clipboard, open the touchpad. */
public abstract class PcTile extends TileService {

    @Override
    public void onStartListening() {
        Tile tile = getQsTile();
        if (tile == null) return;
        boolean chosen = Prefs.deviceAddress(this) != null;
        tile.setState(!chosen ? Tile.STATE_UNAVAILABLE : RemoteControl.get(this).connected() ? Tile.STATE_ACTIVE : Tile.STATE_INACTIVE);
        if (Build.VERSION.SDK_INT >= 29) tile.setSubtitle(chosen ? Prefs.deviceName(this) : "No computer");
        tile.updateTile();
    }

    void say(String text) {
        Toast.makeText(getApplicationContext(), text, Toast.LENGTH_SHORT).show();
    }

    @SuppressWarnings("deprecation")
    void open(Intent intent) {
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        if (Build.VERSION.SDK_INT >= 34) {
            startActivityAndCollapse(PendingIntent.getActivity(this, getClass().getName().hashCode(), intent,
                    PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));
        } else {
            startActivityAndCollapse(intent);
        }
    }

    public static final class Lock extends PcTile {
        @Override
        public void onClick() {
            if (!Prefs.remotePower(this)) say("Turn on power controls in PhoneLink first");
            else if (!RemoteControl.get(this).connected()) say(Prefs.deviceName(this) + " isn't connected");
            else {
                RemoteControl.get(this).command("power", "lock");
                say("Locking " + Prefs.deviceName(this) + "…");
            }
        }
    }

    public static final class Clipboard extends PcTile {
        @Override
        public void onClick() {     // read by a screen that has focus (Android 10+ rule), so not over the lock screen
            unlockAndRun(() -> open(new Intent(this, ClipboardActivity.class).putExtra(ClipboardActivity.EXTRA_MANUAL, true)));
        }
    }

    public static final class Touchpad extends PcTile {
        @Override
        public void onClick() {
            unlockAndRun(() -> open(new Intent(this, MainActivity.class).setAction("com.notifybridge.shortcut.CONTROL_COMPUTER")));
        }
    }
}
