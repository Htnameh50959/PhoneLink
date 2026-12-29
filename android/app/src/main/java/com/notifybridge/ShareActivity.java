package com.notifybridge;

import android.app.Activity;
import android.content.ClipData;
import android.content.ContentResolver;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import android.widget.Toast;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/**
 * "PhoneLink" in the share menu: files and photos go to the computer over
 * Wi-Fi Direct; shared text goes to the computer's clipboard.
 */
public class ShareActivity extends Activity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        try {
            handle(getIntent());
        } finally {
            finish();
        }
    }

    private void handle(Intent intent) {
        if (Prefs.deviceAddress(this) == null) {
            toast("Choose your computer in PhoneLink first");
            startActivity(new Intent(this, MainActivity.class));
            return;
        }
        Set<Uri> uris = shared(intent);

        if (uris.isEmpty()) {
            CharSequence text = intent.getCharSequenceExtra(Intent.EXTRA_TEXT);
            if (text == null || text.toString().trim().isEmpty()) {
                toast("Nothing to send");
                return;
            }
            if (!Prefs.sendText(this)) {
                toast("Sending copied text is turned off in PhoneLink");
                return;
            }
            FastLink.get(this).sendClipboard(text.toString());
            toast("Copied to " + Prefs.deviceName(this));
            return;
        }

        if (!Prefs.sendFiles(this)) {
            toast("File transfers are turned off in PhoneLink");
            startActivity(new Intent(this, MainActivity.class));
            return;
        }
        if (!FastLink.hasPermission(this)) {
            toast("Allow Nearby devices for fast transfers");
            startActivity(new Intent(this, MainActivity.class));
            return;
        }
        List<FastLink.OutFile> files = open(this, uris);
        if (files.isEmpty()) {
            toast("Couldn't open the shared files");
            return;
        }
        FastLink.get(this).sendFiles(files);
        startActivity(new Intent(this, TransferActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
    }

    /**
     * Open every file now: the permission to read a shared or picked file can
     * end when the screen closes, but an open descriptor keeps working for the
     * whole transfer.
     */
    static List<FastLink.OutFile> open(android.content.Context ctx, java.util.Collection<Uri> uris) {
        List<FastLink.OutFile> files = new ArrayList<>();
        ContentResolver cr = ctx.getContentResolver();
        for (Uri u : uris) {
            try {
                ParcelFileDescriptor pfd = cr.openFileDescriptor(u, "r");
                if (pfd == null) continue;
                String name = null;
                long size = -1;
                try (Cursor c = cr.query(u, new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE},
                        null, null, null)) {
                    if (c != null && c.moveToFirst()) {
                        name = c.getString(0);
                        if (!c.isNull(1)) size = c.getLong(1);
                    }
                } catch (RuntimeException ignored) {
                }
                if (size < 0) size = pfd.getStatSize();
                if (size < 0) {
                    pfd.close();
                    continue; // a stream of unknown length: not supported
                }
                if (name == null) name = u.getLastPathSegment() != null ? u.getLastPathSegment() : "file";
                String mime = cr.getType(u);
                files.add(new FastLink.OutFile(name, mime != null ? mime : FastLink.guessMime(name), size, pfd));
            } catch (Exception e) {
                // skip files we can't open
            }
        }
        return files;
    }

    /** Every file in a share. */
    static Set<Uri> shared(Intent intent) {
        Set<Uri> uris = new LinkedHashSet<>();
        if (Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction())) {
            ArrayList<Uri> list = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (list != null) uris.addAll(list);
        } else {
            Uri one = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (one != null) uris.add(one);
        }
        ClipData clip = intent.getClipData();
        if (clip != null) {
            for (int i = 0; i < clip.getItemCount(); i++) {
                Uri u = clip.getItemAt(i).getUri();
                if (u != null) uris.add(u);
            }
        }
        return uris;
    }

    private void toast(String s) {
        Toast.makeText(getApplicationContext(), s, Toast.LENGTH_SHORT).show();
    }
}
