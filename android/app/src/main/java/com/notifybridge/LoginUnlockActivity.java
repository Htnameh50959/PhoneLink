package com.notifybridge;

import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Intent;
import android.hardware.biometrics.BiometricManager;
import android.hardware.biometrics.BiometricPrompt;
import android.os.Build;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.Handler;
import android.os.Looper;
import android.security.keystore.UserNotAuthenticatedException;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;

/**
 * "Unlock laptop": confirm with fingerprint / PIN, then approve the login on the
 * computer's login or lock screen (see {@link LoginUnlock}). The first time,
 * registers this phone's key while `sudo phonelink-login enroll` is open on the
 * computer. Opens from the Quick Settings tile, the notification, or the app.
 */
public class LoginUnlockActivity extends Activity {

    private static final int REQ_CONFIRM = 4201;

    private final Handler main = new Handler(Looper.getMainLooper());
    private TextView title, status;
    private Button action;
    private LoginUnlock login;
    private Runnable afterConfirm;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true);
            setTurnScreenOn(true);
        }
        login = LoginUnlock.get(this);
        login.cancelOffer();

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_HORIZONTAL | Gravity.CENTER_VERTICAL);
        int pad = (int) (28 * getResources().getDisplayMetrics().density);
        root.setPadding(pad, pad, pad, pad);
        root.setBackgroundResource(R.drawable.canvas);
        android.widget.ImageView badge = Ui.hueIcon(this, R.drawable.ic_lock, Ui.Hue.GREEN, 84);
        root.addView(badge);
        title = Ui.bold(this, 26, R.color.text);
        title.setLetterSpacing(-0.02f);
        title.setGravity(Gravity.CENTER);
        title.setPadding(0, pad * 3 / 4, 0, 0);
        title.setText("Unlock " + Prefs.deviceName(this));
        root.addView(title, new LinearLayout.LayoutParams(-1, -2));
        status = Ui.text(this, 16, R.color.text2, false);
        status.setGravity(Gravity.CENTER);
        status.setLineSpacing(Ui.dp(this, 3), 1f);
        status.setPadding(0, pad / 2, 0, pad);
        root.addView(status, new LinearLayout.LayoutParams(-1, -2));
        action = new Button(this);
        action.setTextSize(16);
        Ui.stylePill(action, Ui.Pill.PRIMARY);
        action.setVisibility(View.GONE);
        root.addView(action, new LinearLayout.LayoutParams(-1, Ui.dp(this, 52)));
        Button close = new Button(this);
        close.setText("Close");
        close.setTextSize(16);
        Ui.stylePill(close, Ui.Pill.QUIET);
        close.setOnClickListener(v -> finish());
        LinearLayout.LayoutParams closeLp = new LinearLayout.LayoutParams(-1, Ui.dp(this, 52));
        closeLp.topMargin = Ui.dp(this, 10);
        root.addView(close, closeLp);
        setContentView(root);

        start();
    }

    private void show(String text) {
        main.post(() -> status.setText(text));
    }

    private void offerAction(String label, Runnable run) {
        main.post(() -> {
            action.setText(label);
            action.setVisibility(View.VISIBLE);
            action.setOnClickListener(v -> {
                action.setVisibility(View.GONE);
                run.run();
            });
        });
    }

    // -------------------------------------------------------------- flow --

    private void start() {
        show("Connecting to " + Prefs.deviceName(this) + "…");
        background(() -> {
            try (LoginUnlock.Link link = login.connect()) {
                JSONObject hello = link.hello;
                String state = hello.optString("state");
                boolean computerKnowsUs = hello.optBoolean("enrolled");
                if (!computerKnowsUs && login.enrolled()) login.markEnrolled(false);
                if (!computerKnowsUs || !login.enrolled()) {
                    if (hello.optBoolean("enrolling")) {
                        show("Set up login unlock for " + hello.optString("user") + " on "
                                + hello.optString("host") + "?");
                        offerAction("Set up", () -> confirm(this::enroll));
                    } else {
                        show("One-time setup: on the computer, run\n\nsudo phonelink-login enroll\n\n"
                                + "then tap Try again.");
                        offerAction("Try again", this::start);
                    }
                    return;
                }
                if ("active".equals(state)) {
                    show(Prefs.deviceName(this) + " is already unlocked.");
                    return;
                }
                show("login_screen".equals(state) ? "At the login screen. Confirm it's you."
                        : "Locked. Confirm it's you.");
                main.post(() -> confirm(this::approve));
            } catch (IOException e) {
                if (RemoteLink.get(this).configured()) {
                    startOverInternet();
                    return;
                }
                show(e.getMessage());
                offerAction("Try again", this::start);
            }
        });
    }

    // ------------------------------------------------- over the internet --
    // Out of Bluetooth range: unlocks a locked session (not the login screen, where
    // nobody is signed in and PhoneLink isn't running).

    /** Background thread. */
    private void startOverInternet() {
        show("Not in Bluetooth range. Connecting over the internet…");
        RemoteControl rc = RemoteControl.get(this);
        int before = rc.statusVersion();
        if (!waitFor(20, () -> rc.connected() && rc.statusVersion() != before)) {
            String why = RemoteLink.get(this).error();
            show(why != null ? why : "Couldn't reach " + Prefs.deviceName(this));
            offerAction("Try again", this::start);
        } else if (!rc.status().optBoolean("locked")) {
            show(Prefs.deviceName(this) + " is already unlocked.");
        } else {
            show("Locked. Confirm it's you.");
            main.post(() -> confirm(this::unlockOverInternet));
        }
    }

    private void unlockOverInternet() {
        show("Unlocking…");
        background(() -> {
            RemoteControl rc = RemoteControl.get(this);
            // confirming can take longer than the link stays open unused
            if (waitFor(15, rc::connected)) rc.command("power", "unlock");
            if (waitFor(8, () -> rc.status() != null && !rc.status().optBoolean("locked"))) {
                show("Unlocked.");
                main.postDelayed(this::finish, 1500);
            } else {
                JSONObject s = rc.status();
                show(s == null ? "The computer didn't answer" : s.optString("error", "The computer didn't unlock"));
                offerAction("Try again", this::start);
            }
        });
    }

    /** Keep the internet link wanted and wait until it's so; false when time runs out or we're closed. */
    private boolean waitFor(int seconds, java.util.function.BooleanSupplier check) {
        long end = android.os.SystemClock.elapsedRealtime() + seconds * 1000L;
        while (!isDestroyed() && android.os.SystemClock.elapsedRealtime() < end) {
            if (check.getAsBoolean()) return true;
            RemoteLink.get(this).want();
            android.os.SystemClock.sleep(200);
        }
        return false;
    }

    private void enroll() {
        show("Setting up…");
        background(() -> {
            try (LoginUnlock.Link link = login.connect()) {
                JSONObject msg = new JSONObject();
                msg.put("type", "login_enroll");
                msg.put("pubkey", login.newKey());
                msg.put("phone", Build.MANUFACTURER + " " + Build.MODEL);
                link.send(msg);
                JSONObject reply = link.read();
                if ("login_enrolled".equals(reply.optString("type"))) {
                    login.markEnrolled(true);
                    show("Done. From now on, tap Unlock laptop (Quick Settings) or the notification "
                            + "when the computer is locked or at its login screen.");
                    offerAction("Unlock now", this::start);
                } else {
                    show(reply.optString("error", "Setup failed"));
                    offerAction("Try again", this::start);
                }
            } catch (Exception e) {
                show("Setup failed: " + e.getMessage());
                offerAction("Try again", this::start);
            }
        });
    }

    private void approve() {
        show("Unlocking…");
        background(() -> {
            try (LoginUnlock.Link link = login.connect()) {
                link.send(new JSONObject().put("type", "login_start"));
                JSONObject challenge = link.read();
                if (!"login_challenge".equals(challenge.optString("type"))) {
                    show(challenge.optString("error", "The computer refused"));
                    offerAction("Try again", this::start);
                    return;
                }
                String sig;
                try {
                    sig = login.sign(challenge.optString("host"), challenge.optString("user"),
                            challenge.optString("nonce"));
                } catch (UserNotAuthenticatedException e) {
                    // confirmed in a way the key doesn't accept (face unlock, say): ask again
                    main.post(() -> confirmWithPrompt(this::approve));
                    return;
                }
                link.send(new JSONObject().put("type", "login_approve").put("sig", sig));
                JSONObject reply = link.read();
                if (!"login_ok".equals(reply.optString("type"))) {
                    show(reply.optString("error", "The computer refused"));
                    offerAction("Try again", this::start);
                    return;
                }
                if (reply.optBoolean("unlocked")) {
                    show("Unlocked.");
                    main.postDelayed(this::finish, 1500);
                } else {
                    show("Approved. Now click your name on " + Prefs.deviceName(this)
                            + " within a minute: it logs in without the password.\n\n"
                            + "Saved passwords (Wi-Fi, browser) may ask for your password once.");
                }
            } catch (IOException | JSONException e) {
                show(e.getMessage());
                offerAction("Try again", this::start);
            } catch (Exception e) {
                if (e instanceof android.security.keystore.KeyPermanentlyInvalidatedException) {
                    login.markEnrolled(false);
                    show("This phone's screen lock changed, so set up login unlock again:\n\n"
                            + "sudo phonelink-login enroll");
                } else {
                    show("Couldn't sign: " + e.getMessage());
                }
                offerAction("Try again", this::start);
            }
        });
    }

    // ------------------------------------------------------- confirming --

    /** Fingerprint / PIN. Unlocking the phone itself counts when it's locked. */
    private void confirm(Runnable then) {
        KeyguardManager km = getSystemService(KeyguardManager.class);
        if (km == null || !km.isDeviceSecure()) {
            show("Set a screen lock on this phone first: unlocking the computer needs it.");
            return;
        }
        if (km.isKeyguardLocked() && Build.VERSION.SDK_INT >= 26) {
            km.requestDismissKeyguard(this, new KeyguardManager.KeyguardDismissCallback() {
                @Override
                public void onDismissSucceeded() {
                    then.run();
                }

                @Override
                public void onDismissCancelled() {
                    show("Cancelled.");
                    offerAction("Try again", LoginUnlockActivity.this::start);
                }
            });
            return;
        }
        confirmWithPrompt(then);
    }

    private void confirmWithPrompt(Runnable then) {
        String what = "Unlock " + Prefs.deviceName(this);
        if (Build.VERSION.SDK_INT >= 30) {
            BiometricPrompt prompt = new BiometricPrompt.Builder(this)
                    .setTitle(what)
                    .setSubtitle("Confirm it's you")
                    .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG
                            | BiometricManager.Authenticators.DEVICE_CREDENTIAL)
                    .build();
            prompt.authenticate(new CancellationSignal(), getMainExecutor(),
                    new BiometricPrompt.AuthenticationCallback() {
                        @Override
                        public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                            then.run();
                        }

                        @Override
                        public void onAuthenticationError(int code, CharSequence message) {
                            show(String.valueOf(message));
                            offerAction("Try again", LoginUnlockActivity.this::start);
                        }
                    });
        } else {
            KeyguardManager km = getSystemService(KeyguardManager.class);
            @SuppressWarnings("deprecation")
            Intent intent = km == null ? null : km.createConfirmDeviceCredentialIntent(what, "Confirm it's you");
            if (intent == null) return;
            afterConfirm = then;
            startActivityForResult(intent, REQ_CONFIRM);
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_CONFIRM) return;
        Runnable then = afterConfirm;
        afterConfirm = null;
        if (resultCode == RESULT_OK && then != null) then.run();
        else offerAction("Try again", this::start);
    }

    private void background(Runnable work) {
        Thread t = new Thread(work, "login-unlock");
        t.setDaemon(true);
        t.start();
    }
}
