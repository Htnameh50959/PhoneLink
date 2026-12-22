package com.notifybridge;

import android.annotation.SuppressLint;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.Layout;
import android.text.StaticLayout;
import android.text.TextPaint;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;

/**
 * The phone as the computer's touchpad, with the gestures a laptop's has:
 *   one finger        move the pointer (faster flicks go further)
 *   tap               left click; tap twice for a double click
 *   two-finger tap    right click; three-finger tap: middle click
 *   two fingers       scroll
 *   long press, or tap then hold: drag (the button stays down until you lift)
 */
final class TouchpadView extends View {

    private static final long TAP_MS = 220;
    private static final long LONG_PRESS_MS = 450;
    private static final long TAP_HOLD_MS = 280;

    private final RemoteControl rc;
    private final float density, slop;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Paint bg = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final TextPaint hint = new TextPaint(Paint.ANTI_ALIAS_FLAG);
    private final RectF rect = new RectF();
    private StaticLayout hintLayout;
    private int hintWidth = -1;

    /** How far the pointer travels per swipe (1 is the normal speed). */
    private float speed = 1f;

    private float downX, downY, lastX, lastY, lastCx, lastCy, startCx, startCy;
    private long downAt, lastMoveAt, lastTapAt;
    private float lastTapX, lastTapY;
    private int maxPointers;
    /** Long-press or tap-then-hold seen: the button goes down once the finger moves.
     *  A second finger landing first makes it a scroll instead of a drag. */
    private boolean dragArmed;
    private boolean moved, dragging, scrolling, recenter;

    private final Runnable longPress = () -> {
        if (!moved && maxPointers == 1) armDrag();
    };

    TouchpadView(Context c, RemoteControl rc, int cardColor, int textColor) {
        super(c);
        this.rc = rc;
        density = getResources().getDisplayMetrics().density;
        slop = ViewConfiguration.get(c).getScaledTouchSlop();
        bg.setColor(cardColor);
        hint.setColor(textColor);
        hint.setTextSize(13.5f * getResources().getDisplayMetrics().scaledDensity);
        setContentDescription("Touchpad");
    }

    void setSpeed(float s) {
        speed = Math.max(0.4f, Math.min(2.5f, s));
    }

    @Override
    protected void onDraw(Canvas canvas) {
        rect.set(0, 0, getWidth(), getHeight());
        canvas.drawRoundRect(rect, 14 * density, 14 * density, bg);
        int w = (int) (getWidth() - 48 * density);
        if (w <= 0) return;
        if (hintWidth != w) {
            String text = "Move with one finger · Tap to click\nTwo fingers to scroll · Two-finger tap for right-click\n"
                    + "Long-press, or tap then hold, to drag";
            hintLayout = StaticLayout.Builder.obtain(text, 0, text.length(), hint, w)
                    .setAlignment(Layout.Alignment.ALIGN_CENTER).setLineSpacing(4 * density, 1f).build();
            hintWidth = w;
        }
        canvas.save();
        canvas.translate(24 * density, getHeight() - hintLayout.getHeight() - 20 * density);
        hintLayout.draw(canvas);
        canvas.restore();
    }

    @SuppressLint("ClickableViewAccessibility")
    @Override
    public boolean onTouchEvent(MotionEvent e) {
        long now = SystemClock.uptimeMillis();
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                downX = lastX = e.getX();
                downY = lastY = e.getY();
                downAt = lastMoveAt = now;
                maxPointers = 1;
                moved = scrolling = dragging = dragArmed = false;
                // tapped a moment ago, near here, and now holding: drag
                if (now - lastTapAt < TAP_HOLD_MS && Math.hypot(downX - lastTapX, downY - lastTapY) < 40 * density) {
                    armDrag();
                } else {
                    handler.postDelayed(longPress, LONG_PRESS_MS);
                }
                return true;

            case MotionEvent.ACTION_POINTER_DOWN:
                maxPointers = Math.max(maxPointers, e.getPointerCount());
                handler.removeCallbacks(longPress);
                dragArmed = false; // two fingers: scroll, not drag
                lastCx = startCx = centroidX(e);
                lastCy = startCy = centroidY(e);
                return true;

            case MotionEvent.ACTION_POINTER_UP:
                recenter = true; // the centre of the fingers jumps when one lifts
                return true;

            case MotionEvent.ACTION_MOVE: {
                if (e.getPointerCount() >= 2) {
                    float cx = centroidX(e), cy = centroidY(e);
                    if (recenter) {
                        lastCx = cx;
                        lastCy = cy;
                        recenter = false;
                        return true;
                    }
                    float dx = cx - lastCx, dy = cy - lastCy;
                    lastCx = cx;
                    lastCy = cy;
                    if (!scrolling && !moved && Math.hypot(cx - startCx, cy - startCy) < slop) return true;
                    moved = scrolling = true;
                    // natural scrolling: the page follows the fingers
                    rc.scroll(-dx / density * 0.7f, -dy / density * 0.7f);
                    return true;
                }
                if (maxPointers > 1) return true; // lifting fingers after a scroll: don't jump the pointer
                float x = e.getX(), y = e.getY();
                if (!moved && Math.hypot(x - downX, y - downY) < slop) return true;
                if (!moved) handler.removeCallbacks(longPress);
                moved = true;
                if (dragArmed) startDrag();
                float dx = x - lastX, dy = y - lastY;
                long dt = Math.max(1, now - lastMoveAt);
                lastX = x;
                lastY = y;
                lastMoveAt = now;
                // gentle acceleration: slow moves are precise, quick ones cross the screen
                float velocity = (float) Math.hypot(dx, dy) / density / dt; // dp per ms
                float acceleration = 1.4f * (1f + Math.min(2.2f, Math.max(0f, velocity - 0.25f) * 1.6f));
                float gain = speed * acceleration;
                rc.move(dx / density * gain, dy / density * gain);
                return true;
            }

            case MotionEvent.ACTION_UP:
                handler.removeCallbacks(longPress);
                if (dragging) {
                    dragging = false;
                    rc.button("left", "up");
                    lastTapAt = 0;
                    if (scrolling) rc.scrollEnd();
                } else if (dragArmed) {
                    // held without moving: still a click (a second one after a tap: double click)
                    rc.button("left", "click");
                    lastTapAt = 0;
                } else if (scrolling) {
                    rc.scrollEnd();
                } else if (!moved && now - downAt < TAP_MS + 150) {
                    String b = maxPointers >= 3 ? "middle" : maxPointers == 2 ? "right" : "left";
                    rc.button(b, "click");
                    if (maxPointers == 1) {
                        lastTapAt = now;
                        lastTapX = e.getX();
                        lastTapY = e.getY();
                    }
                    performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK);
                }
                return true;

            case MotionEvent.ACTION_CANCEL:
                handler.removeCallbacks(longPress);
                if (dragging) rc.button("left", "up");
                if (scrolling) rc.scrollEnd();
                dragging = scrolling = dragArmed = false;
                return true;
        }
        return super.onTouchEvent(e);
    }

    private void armDrag() {
        dragArmed = true;
        performHapticFeedback(HapticFeedbackConstants.LONG_PRESS);
    }

    private void startDrag() {
        dragArmed = false;
        dragging = true;
        rc.button("left", "down");
    }

    private static float centroidX(MotionEvent e) {
        float s = 0;
        for (int i = 0; i < e.getPointerCount(); i++) s += e.getX(i);
        return s / e.getPointerCount();
    }

    private static float centroidY(MotionEvent e) {
        float s = 0;
        for (int i = 0; i < e.getPointerCount(); i++) s += e.getY(i);
        return s / e.getPointerCount();
    }
}
