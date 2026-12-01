package com.notifybridge;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.content.ComponentName;
import android.content.Context;
import android.graphics.Path;
import android.graphics.Point;
import android.hardware.display.DisplayManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.TextUtils;
import android.view.Display;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Lets the computer use the phone while its screen is shown there
 * (desktop/phone_screen.py): clicks and drags become touches, the wheel
 * scrolls, Back / Home / Recents, and typing into the focused text box.
 * Messages arrive over Bluetooth as {"type": "phone_input", "e": …} with
 * positions from 0 to 1 across the screen.
 *
 * Android only lets an Accessibility service do this, so it has to be turned
 * on once in Settings › Accessibility › PhoneLink.
 */
public final class PhoneControlService extends AccessibilityService {

    private static volatile PhoneControlService instance;
    private final Handler main = new Handler(Looper.getMainLooper());

    // Infinite Collaboration: the computer's mouse and keyboard drive the phone
    // without mirroring; a small cursor shows where the pointer is.
    private static volatile boolean collab;
    private android.view.View cursor;

    static void setCollab(boolean on) {
        collab = on;
        PhoneControlService s = instance;
        if (s != null) s.main.post(() -> {
            if (!on) s.hideCursor();
        });
    }

    static boolean collabActive() { return collab; }

    private void moveCursor(double nx, double ny) {
        android.view.WindowManager wm = getSystemService(android.view.WindowManager.class);
        if (wm == null) return;
        Point sz = screen();
        int size = Math.round(22 * getResources().getDisplayMetrics().density);
        android.view.WindowManager.LayoutParams lp;
        if (cursor == null) {
            cursor = new android.view.View(this) {
                private final android.graphics.Paint fill = new android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG);
                @Override protected void onDraw(android.graphics.Canvas c) {
                    float r = getWidth() / 2f;
                    fill.setColor(0xFFFFFFFF);
                    c.drawCircle(r, r, r - 1, fill);
                    fill.setColor(0xFF3563D6);
                    c.drawCircle(r, r, r * 0.62f, fill);
                }
            };
            lp = new android.view.WindowManager.LayoutParams(size, size,
                    android.view.WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                    android.view.WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                            | android.view.WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
                            | android.view.WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                    android.graphics.PixelFormat.TRANSLUCENT);
            lp.gravity = android.view.Gravity.TOP | android.view.Gravity.START;
            lp.x = (int) (clamp((float) nx) * sz.x) - size / 2;
            lp.y = (int) (clamp((float) ny) * sz.y) - size / 2;
            wm.addView(cursor, lp);
            return;
        }
        lp = (android.view.WindowManager.LayoutParams) cursor.getLayoutParams();
        lp.x = (int) (clamp((float) nx) * sz.x) - size / 2;
        lp.y = (int) (clamp((float) ny) * sz.y) - size / 2;
        wm.updateViewLayout(cursor, lp);
    }

    private void hideCursor() {
        if (cursor == null) return;
        android.view.WindowManager wm = getSystemService(android.view.WindowManager.class);
        try {
            if (wm != null) wm.removeView(cursor);
        } catch (RuntimeException ignored) {
        }
        cursor = null;
    }

    /** Turned on in Accessibility settings (and running). */
    static boolean enabled() { return instance != null; }

    /** Turned on in settings, even if Android hasn't started it yet. */
    static boolean allowed(Context c) {
        String on = Settings.Secure.getString(c.getContentResolver(), Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
        if (TextUtils.isEmpty(on)) return false;
        ComponentName me = new ComponentName(c, PhoneControlService.class);
        for (String s : on.split(":")) {
            ComponentName cn = ComponentName.unflattenFromString(s);
            if (me.equals(cn)) return true;
        }
        return false;
    }

    @Override
    protected void onServiceConnected() {
        instance = this;
    }

    /**
     * vivo's i Manager keeps switching third-party Accessibility services off. With
     * WRITE_SECURE_SETTINGS granted once over USB
     *     adb shell pm grant com.notifybridge android.permission.WRITE_SECURE_SETTINGS
     * PhoneLink switches this one back on (only if you turned it on and didn't turn
     * it off from PhoneLink's own row). Called every 30 s while the notification
     * listener runs, and when the app is opened.
     */
    static void repair(Context c) {
        if (allowed(c) || !Prefs.controlWanted(c)) return;
        if (c.checkSelfPermission("android.permission.WRITE_SECURE_SETTINGS")
                != android.content.pm.PackageManager.PERMISSION_GRANTED) return;
        try {
            String cur = Settings.Secure.getString(c.getContentResolver(), Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
            String me = new ComponentName(c, PhoneControlService.class).flattenToString();
            String list = TextUtils.isEmpty(cur) ? me : cur + ":" + me;
            Settings.Secure.putString(c.getContentResolver(), Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES, list);
            Settings.Secure.putInt(c.getContentResolver(), Settings.Secure.ACCESSIBILITY_ENABLED, 1);
            android.util.Log.i("PhoneLinkControl", "Accessibility was turned off; switched it back on");
        } catch (SecurityException ignored) {
        }
    }

    @Override
    public boolean onUnbind(android.content.Intent intent) {
        instance = null;
        return super.onUnbind(intent);
    }

    @Override
    public void onDestroy() {
        hideCursor();
        instance = null;
        super.onDestroy();
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) { }

    @Override
    public void onInterrupt() { }

    /** A message from the computer (Bluetooth thread). */
    static void handle(JSONObject msg) {
        PhoneControlService s = instance;
        if (s == null || !Prefs.controlWanted(s) || !(MirrorService.running() || collab)) return;
        s.main.post(() -> {
            if (!Prefs.controlWanted(s) || !(MirrorService.running() || collab)) return;
            try {
                s.act(msg);
            } catch (RuntimeException ignored) {
                // a gesture Android refused, or a text box that went away
            }
        });
    }

    private void act(JSONObject m) {
        switch (m.optString("e")) {
            case "cursor":
                if (collab) moveCursor(m.optDouble("x", 0.5), m.optDouble("y", 0.5));
                break;
            case "cursor_hide":
                hideCursor();
                break;
            case "stroke":
                stroke(m.optJSONArray("pts"));
                break;
            case "scroll":
                scroll(m.optDouble("x", 0.5), m.optDouble("y", 0.5), m.optDouble("dy", 0), m.optDouble("dx", 0));
                break;
            case "back":
                performGlobalAction(GLOBAL_ACTION_BACK);
                break;
            case "home":
                performGlobalAction(GLOBAL_ACTION_HOME);
                break;
            case "recents":
                performGlobalAction(GLOBAL_ACTION_RECENTS);
                break;
            case "notifications":
                performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS);
                break;
            case "power":
                if (Build.VERSION.SDK_INT >= 28) performGlobalAction(GLOBAL_ACTION_LOCK_SCREEN);
                break;
            case "text":
                type(m.optString("text"));
                break;
            case "key":
                key(m.optString("key"));
                break;
        }
    }

    // ----------------------------------------------------------- touches --

    private Point screen() {
        Display d = getSystemService(DisplayManager.class).getDisplay(Display.DEFAULT_DISPLAY);
        Point p = new Point();
        d.getRealSize(p);
        return p;
    }

    /** A press, drag or long-press: [[x, y, ms since press], …], replayed with the same timing. */
    private void stroke(JSONArray pts) {
        if (pts == null || pts.length() == 0) return;
        Point sz = screen();
        Path path = new Path();
        long duration = 1;
        for (int i = 0; i < pts.length(); i++) {
            JSONArray p = pts.optJSONArray(i);
            if (p == null) continue;
            float x = clamp((float) p.optDouble(0)) * (sz.x - 1);
            float y = clamp((float) p.optDouble(1)) * (sz.y - 1);
            if (i == 0) path.moveTo(x, y);
            else path.lineTo(x, y);
            duration = Math.max(duration, p.optLong(2));
        }
        duration = Math.min(Math.max(duration, 40), GestureDescription.getMaxGestureDuration());
        dispatchGesture(new GestureDescription.Builder()
                .addStroke(new GestureDescription.StrokeDescription(path, 0, duration)).build(), null, null);
    }

    /** The mouse wheel: a short swipe at the pointer (dy > 0 shows what's further down). */
    private void scroll(double x, double y, double dy, double dx) {
        if (dy == 0 && dx == 0) return;
        Point sz = screen();
        float sx = clamp((float) x) * (sz.x - 1), sy = clamp((float) y) * (sz.y - 1);
        float step = Math.min(sz.x, sz.y) * 0.18f;
        float ex = sx - (float) Math.max(-4, Math.min(4, dx)) * step;
        float ey = sy - (float) Math.max(-4, Math.min(4, dy)) * step;
        ex = Math.max(1, Math.min(sz.x - 2, ex));
        ey = Math.max(1, Math.min(sz.y - 2, ey));
        Path path = new Path();
        path.moveTo(sx, sy);
        path.lineTo(ex, ey);
        dispatchGesture(new GestureDescription.Builder()
                .addStroke(new GestureDescription.StrokeDescription(path, 0, 220)).build(), null, null);
    }

    private static float clamp(float v) {
        return Math.max(0f, Math.min(1f, v));
    }

    // ------------------------------------------------------------ typing --

    private AccessibilityNodeInfo focusedField() {
        AccessibilityNodeInfo n = findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        return n != null && n.isEditable() ? n : null;
    }

    private CharSequence currentText(AccessibilityNodeInfo n) {
        CharSequence t = n.getText();
        if (t == null || (Build.VERSION.SDK_INT >= 26 && n.isShowingHintText())) return "";
        return t;
    }

    private void type(String text) {
        if (text.isEmpty()) return;
        AccessibilityNodeInfo n = focusedField();
        if (n == null) return;
        String cur = currentText(n).toString();
        int s = n.getTextSelectionStart(), e = n.getTextSelectionEnd();
        if (s < 0 || e < 0 || s > cur.length() || e > cur.length()) s = e = cur.length();
        int a = Math.min(s, e), b = Math.max(s, e);
        setText(n, cur.substring(0, a) + text + cur.substring(b), a + text.length());
    }

    private void key(String key) {
        AccessibilityNodeInfo n = focusedField();
        if ("Escape".equals(key)) {
            performGlobalAction(GLOBAL_ACTION_BACK);
            return;
        }
        if (n == null) return;
        String cur = currentText(n).toString();
        int s = n.getTextSelectionStart(), e = n.getTextSelectionEnd();
        if (s < 0 || e < 0 || s > cur.length() || e > cur.length()) s = e = cur.length();
        int a = Math.min(s, e), b = Math.max(s, e);
        switch (key) {
            case "BackSpace":
                if (a != b) setText(n, cur.substring(0, a) + cur.substring(b), a);
                else if (a > 0) setText(n, cur.substring(0, a - 1) + cur.substring(a), a - 1);
                break;
            case "Delete":
                if (a != b) setText(n, cur.substring(0, a) + cur.substring(b), a);
                else if (a < cur.length()) setText(n, cur.substring(0, a) + cur.substring(a + 1), a);
                break;
            case "Left":
                select(n, Math.max(0, a - 1));
                break;
            case "Right":
                select(n, Math.min(cur.length(), b + 1));
                break;
            case "Home":
                select(n, 0);
                break;
            case "End":
                select(n, cur.length());
                break;
            case "Return":
                if (Build.VERSION.SDK_INT >= 30 && hasAction(n, AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.getId())) {
                    n.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.getId());
                } else if (n.isMultiLine()) {
                    type("\n");
                }
                break;
        }
    }

    private static boolean hasAction(AccessibilityNodeInfo n, int id) {
        for (AccessibilityNodeInfo.AccessibilityAction a : n.getActionList()) if (a.getId() == id) return true;
        return false;
    }

    private static void setText(AccessibilityNodeInfo n, String text, int cursor) {
        Bundle b = new Bundle();
        b.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text);
        n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, b);
        select(n, cursor);
    }

    private static void select(AccessibilityNodeInfo n, int at) {
        Bundle b = new Bundle();
        b.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_START_INT, at);
        b.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_END_INT, at);
        n.performAction(AccessibilityNodeInfo.ACTION_SET_SELECTION, b);
    }
}
