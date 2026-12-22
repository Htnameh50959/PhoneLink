package com.notifybridge;

import android.app.PendingIntent;
import android.content.Intent;
import android.os.Build;
import android.service.quicksettings.Tile;
import android.service.quicksettings.TileService;

/** Quick Settings "Unlock laptop": opens {@link LoginUnlockActivity}. */
public class LoginTileService extends TileService {

    @Override
    public void onStartListening() {
        Tile tile = getQsTile();
        if (tile == null) return;
        tile.setState(Prefs.deviceAddress(this) == null ? Tile.STATE_UNAVAILABLE : Tile.STATE_INACTIVE);
        tile.setLabel("Unlock laptop");
        tile.updateTile();
    }

    @Override
    public void onClick() {
        Intent open = new Intent(this, LoginUnlockActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        if (Build.VERSION.SDK_INT >= 34) {
            startActivityAndCollapse(PendingIntent.getActivity(this, 0, open,
                    PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));
        } else {
            startActivityAndCollapse(open);
        }
    }
}
