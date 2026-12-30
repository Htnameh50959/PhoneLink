package com.notifybridge;

import android.annotation.SuppressLint;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Rect;
import android.graphics.RectF;
import android.os.Build;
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

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Set;

/**
 * The phone as the computer's touchpad, with the gestures a laptop's has:
 *   one finger        move the pointer (faster flicks go further)
 *   tap               left click; tap twice for a double click
 *   two-finger tap    right click; three-finger tap: middle click
 *   two fingers       scroll
 *   long press, or tap then hold: drag (the button stays down until you lift)
 *   two-finger pinch  zoom
 * With the Laptop Gestures extension on the computer, also its edge, corner and three-
 * to five-finger gestures (TouchGestures), doing what they're set to do there.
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

    private static final float DP_PER_MM = 160 / 25.4f;
    private static final float EDGE_MM = 6;
    private static final int UNDECIDED = 0, SCROLL = 1, PINCH = 2;

    private Set<String> active = Collections.emptySet();
    private TouchGestures gestures;         // null: nothing on the computer to run them
    private final Paint strip = new Paint(Paint.ANTI_ALIAS_FLAG);
    private int twoFingers;
    private float startApart, zoomedApart;

    private final Runnable tick = new Runnable() {
        @Override public void run() {
            if (gestures == null) return;
            send(gestures.ticked(SystemClock.uptimeMillis() / 1000.0));
            handler.postDelayed(this, 60);
        }
    };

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
        strip.setColor(textColor);
        strip.setAlpha(60);
        strip.setStrokeWidth(density);
        setContentDescription("Touchpad");
    }

    /** The gestures that do something on the computer (RemoteControl.gestures). */
    void setGestures(Set<String> ids) {
        if (ids.equals(active)) return;
        active = ids;
        if (gestures != null) send(gestures.cancel());
        setUpGestures();
    }

    private void setUpGestures() {
        handler.removeCallbacks(tick);
        gestures = null;
        if (!active.isEmpty() && getWidth() > 0 && getHeight() > 0) {
            // A finger sliding in from outside is first seen by the page around, not here,
            // so a swipe may start anywhere in the strip
            gestures = new TouchGestures(mm(getWidth()), mm(getHeight()), EDGE_MM, EDGE_MM);
            gestures.setActive(active);
        }
        if (Build.VERSION.SDK_INT >= 29) {      // the phone's own Back swipe; Android allows 200 dp a side
            List<Rect> ours = new ArrayList<>();
            if (gestures != null) {
                int s = Math.round(EDGE_MM * DP_PER_MM * density), half = Math.round(100 * density);
                int top = Math.max(0, getHeight() / 2 - half), bottom = Math.min(getHeight(), getHeight() / 2 + half);
                ours.add(new Rect(0, top, s, bottom));
                ours.add(new Rect(getWidth() - s, top, getWidth(), bottom));
            }
            setSystemGestureExclusionRects(ours);
        }
        hintWidth = -1;
        invalidate();
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldW, int oldH) {
        super.onSizeChanged(w, h, oldW, oldH);
        if (gestures != null) send(gestures.cancel());
        setUpGestures();
    }

    private double mm(float px) {
        return px / density / DP_PER_MM;
    }

    /** Tell the recogniser where the fingers are; `without` is the index of one that's lifting. */
    private void recognise(MotionEvent e, int without) {
        int n = e.getPointerCount() - (without >= 0 ? 1 : 0);
        int[] ids = new int[n];
        double[] xs = new double[n], ys = new double[n];
        for (int i = 0, k = 0; i < e.getPointerCount(); i++) {
            if (i == without) continue;
            ids[k] = e.getPointerId(i);
            xs[k] = mm(e.getX(i));
            ys[k++] = mm(e.getY(i));
        }
        gestures.setKeys(rc.isSticky("Control"), rc.isSticky("Shift"), rc.isSticky("Alt"));
        send(gestures.frame(e.getEventTime() / 1000.0, ids, xs, ys));
    }

    private void send(List<String> found) {
        for (String g : found) {
            int at = g.indexOf(':');
            String id = at < 0 ? g : g.substring(0, at), detail = at < 0 ? null : g.substring(at + 1);
            if (id.equals("G16")) rc.window(detail);
            else rc.gesture(id, detail);
            if (id.startsWith("T")) rc.clearSticky();       // Ctrl, Shift or Alt went into the corner
            if (id.equals("P09")) dragArmed = false;        // tap and hold does this instead of dragging
        }
        if (!found.isEmpty()) performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK);
    }

    void setSpeed(float s) {
        speed = Math.max(0.4f, Math.min(2.5f, s));
    }

    @Override
    protected void onDraw(Canvas canvas) {
        rect.set(0, 0, getWidth(), getHeight());
        canvas.drawRoundRect(rect, 14 * density, 14 * density, bg);
        float s = EDGE_MM * DP_PER_MM * density, r = getWidth() - s, b = getHeight() - s;
        if (gestures != null) {
            if (gestures.inUse("left")) canvas.drawLine(s, s, s, b, strip);
            if (gestures.inUse("right")) canvas.drawLine(r, s, r, b, strip);
            if (gestures.inUse("top")) canvas.drawLine(s, s, r, s, strip);
            if (gestures.inUse("bottom")) canvas.drawLine(s, b, r, b, strip);
        }
        int w = (int) (getWidth() - (gestures == null ? 48 * density : 2 * s + 16 * density));
        if (w <= 0) return;
        if (hintWidth != w) {
            String text = "Move with one finger · Tap to click\nTwo fingers to scroll · Two-finger tap for right-click\n"
                    + "Long-press, or tap then hold, to drag · Pinch to zoom"
                    + (gestures == null ? "" : "\nEdges, corners and 3–5 fingers work like the laptop's touchpad");
            hintLayout = StaticLayout.Builder.obtain(text, 0, text.length(), hint, w)
                    .setAlignment(Layout.Alignment.ALIGN_CENTER).setLineSpacing(4 * density, 1f).build();
            hintWidth = w;
        }
        canvas.save();
        canvas.translate((getWidth() - w) / 2f,
                getHeight() - hintLayout.getHeight() - 20 * density - (gestures == null ? 0 : s));
        hintLayout.draw(canvas);
        canvas.restore();
    }

    @SuppressLint("ClickableViewAccessibility")
    @Override
    public boolean onTouchEvent(MotionEvent e) {
        long now = SystemClock.uptimeMillis();
        int action = e.getActionMasked();
        if (gestures != null && action != MotionEvent.ACTION_CANCEL) {
            recognise(e, action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_POINTER_UP
                    ? e.getActionIndex() : -1);
        }
        switch (action) {
            case MotionEvent.ACTION_DOWN:
                downX = lastX = e.getX();
                downY = lastY = e.getY();
                downAt = now;
                lastMoveAt = e.getEventTime();
                maxPointers = 1;
                moved = scrolling = dragging = dragArmed = false;
                // tapped a moment ago, near here, and now holding: drag
                if (now - lastTapAt < TAP_HOLD_MS && Math.hypot(downX - lastTapX, downY - lastTapY) < 40 * density) {
                    armDrag();
                    if (gestures != null) gestures.giveUp();
                } else if (gestures == null || !gestures.atEdge()) {    // resting at an edge is a gesture
                    handler.postDelayed(longPress, LONG_PRESS_MS);
                }
                if (gestures != null) {
                    handler.removeCallbacks(tick);
                    handler.postDelayed(tick, 60);
                }
                return true;

            case MotionEvent.ACTION_POINTER_DOWN:
                maxPointers = Math.max(maxPointers, e.getPointerCount());
                handler.removeCallbacks(longPress);
                dragArmed = false; // two fingers: scroll, not drag
                lastCx = startCx = centroidX(e);
                lastCy = startCy = centroidY(e);
                twoFingers = UNDECIDED;
                startApart = zoomedApart = apart(e);
                if (gestures == null) return true;
                if (dragging) {
                    gestures.giveUp();
                } else if (maxPointers >= 3 && scrolling) {     // it was going to be three fingers
                    rc.scrollEnd();
                    scrolling = false;
                }
                return true;

            case MotionEvent.ACTION_POINTER_UP:
                recenter = true; // the centre of the fingers jumps when one lifts
                return true;

            case MotionEvent.ACTION_MOVE: {
                if (gestures != null && maxPointers >= 3 && !dragging) {
                    if (gestures.multiMoved()) moved = true;
                    if (gestures.dragging()) {
                        float k = 1.4f * speed * DP_PER_MM;
                        rc.moveWindow((float) gestures.stepX() * k, (float) gestures.stepY() * k);
                    }
                    return true;
                }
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
                    if (e.getPointerCount() == 2 && twoFingers != SCROLL && !scrolling && !dragging) {
                        float apart = apart(e), change = Math.abs(apart - startApart);
                        double gone = Math.hypot(cx - startCx, cy - startCy);
                        if (twoFingers == UNDECIDED) {
                            // Fingers moving together scroll; moving apart or closer zooms
                            if (gone >= slop && gone > 0.6 * change) {
                                twoFingers = SCROLL;
                            } else if (change >= 4 * DP_PER_MM * density) {
                                twoFingers = PINCH;
                                zoomedApart = startApart;
                            } else {
                                return true;
                            }
                        }
                        if (twoFingers == PINCH) {
                            moved = true;
                            int steps = (int) ((apart - zoomedApart) / (6 * DP_PER_MM * density));
                            // One finger resting at an edge zooms the whole screen instead
                            if (steps != 0 && (gestures == null || !gestures.edgePinch())) rc.zoom(steps);
                            zoomedApart += steps * 6 * DP_PER_MM * density;
                            return true;
                        }
                    }
                    if (!scrolling && !moved && Math.hypot(cx - startCx, cy - startCy) < slop) return true;
                    moved = scrolling = true;
                    // natural scrolling: the page follows the fingers
                    rc.scroll(-dx / density * 0.7f, -dy / density * 0.7f);
                    return true;
                }
                if (maxPointers > 1) return true; // lifting fingers after a scroll: don't jump the pointer
                float x = e.getX(), y = e.getY();
                if (gestures != null && !dragging && !dragArmed) {
                    if (gestures.fired()) return true;
                    if (gestures.holding(e.getEventTime() / 1000.0)) {
                        if (Math.hypot(x - downX, y - downY) >= slop) moved = true;
                        lastX = x;
                        lastY = y;
                        lastMoveAt = e.getEventTime();
                        return true;
                    }
                    if (gestures.atEdge()) gestures.giveUp();       // it's the pointer after all
                }
                if (!moved && Math.hypot(x - downX, y - downY) < slop) return true;
                if (!moved) handler.removeCallbacks(longPress);
                moved = true;
                if (dragArmed) startDrag();
                float dx = x - lastX, dy = y - lastY;
                long dt = Math.max(1, e.getEventTime() - lastMoveAt);
                lastX = x;
                lastY = y;
                lastMoveAt = e.getEventTime();
                // gentle acceleration: slow moves are precise, quick ones cross the screen
                float velocity = (float) Math.hypot(dx, dy) / density / dt; // dp per ms
                float acceleration = 1.4f * (1f + Math.min(2.2f, Math.max(0f, velocity - 0.25f) * 1.6f));
                float gain = speed * acceleration;
                rc.move(dx / density * gain, dy / density * gain);
                return true;
            }

            case MotionEvent.ACTION_UP:
                handler.removeCallbacks(longPress);
                handler.removeCallbacks(tick);
                if (dragging) {
                    dragging = false;
                    rc.button("left", "up");
                    lastTapAt = 0;
                    if (scrolling) rc.scrollEnd();
                } else if (gestures != null && gestures.fired()) {
                    lastTapAt = 0;
                } else if (dragArmed) {
                    // held without moving: still a click (a second one after a tap: double click)
                    rc.button("left", "click");
                    lastTapAt = 0;
                } else if (scrolling) {
                    rc.scrollEnd();
                } else if (!moved && maxPointers <= 3 && now - downAt < TAP_MS + 150) {
                    String b = maxPointers == 3 ? "middle" : maxPointers == 2 ? "right" : "left";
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
                handler.removeCallbacks(tick);
                if (gestures != null) send(gestures.cancel());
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

    private static float apart(MotionEvent e) {
        return e.getPointerCount() < 2 ? 0
                : (float) Math.hypot(e.getX(0) - e.getX(1), e.getY(0) - e.getY(1));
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
