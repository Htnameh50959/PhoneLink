package com.notifybridge;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.widget.Toast;

import java.util.List;
import java.util.Set;

/**
 * "Continue on computer", in the share menu and in the menu over selected text: a
 * link opens in the computer's browser, text goes to its clipboard, and a picture
 * or PDF opens there when it arrives, if that is turned on on the computer.
 */
public class ContinueActivity extends Activity {

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        try {
            handle(getIntent());
        } finally {
            finish();
        }
    }

    private void handle(Intent intent) {
        Context app = getApplicationContext();
        String pc = Prefs.deviceName(this);
        if (Prefs.deviceAddress(this) == null) {
            say(app, "Choose your computer in PhoneLink first");
            startActivity(new Intent(this, MainActivity.class));
            return;
        }
        boolean selection = Intent.ACTION_PROCESS_TEXT.equals(intent.getAction());
        Set<Uri> uris = ShareActivity.shared(intent);
        if (selection || uris.isEmpty()) {
            CharSequence chars = intent.getCharSequenceExtra(selection ? Intent.EXTRA_PROCESS_TEXT : Intent.EXTRA_TEXT);
            String text = chars == null ? "" : chars.toString();
            // Apps share a page as "Title https://…": the page is what is meant. In selected text it isn't.
            String found = selection ? Rules.onlyLink(text) : Rules.firstLink(text);
            String link = found != null && text.length() > found.length() + 200 ? null : found;   // a letter with a link in it
            if (text.trim().isEmpty()) {
                say(app, "Nothing to continue");
            } else if (link != null) {
                new Thread(() -> {
                    String why = FastLink.get(app).openOnComputer(link);
                    say(app, why == null ? "Opening on " + pc : why);
                }, "continue-link").start();
            } else if (!Prefs.sendText(this)) {
                say(app, "Sending copied text is turned off in PhoneLink");
            } else {
                FastLink.get(this).sendClipboard(text);
                say(app, "On " + pc + "'s clipboard");
            }
            return;
        }
        if (!Prefs.sendFiles(this) || !FastLink.hasPermission(this)) {
            say(app, Prefs.sendFiles(this) ? "Allow Nearby devices for fast transfers" : "File transfers are turned off in PhoneLink");
            startActivity(new Intent(this, MainActivity.class));
            return;
        }
        List<FastLink.OutFile> files = ShareActivity.open(this, uris);
        if (files.isEmpty()) {
            say(app, "Couldn't open the shared files");
            return;
        }
        if (files.size() == 1 && !Prefs.pcCan(this, "open_transfer")) {
            say(app, "Update PhoneLink on " + pc + " to have it open there");
        }
        FastLink.get(this).sendFiles(files, true);
        startActivity(new Intent(this, TransferActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
    }

    private static void say(Context app, String s) {
        new Handler(Looper.getMainLooper()).post(() -> Toast.makeText(app, s, Toast.LENGTH_SHORT).show());
    }
}
