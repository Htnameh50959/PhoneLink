package com.notifybridge;

import android.annotation.SuppressLint;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Matrix;
import android.graphics.Paint;
import android.graphics.RectF;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import android.view.View;
import android.view.ViewConfiguration;

/**
 * The computer's screen, live, and touch on it the way remote-desktop apps do:
 *   tap               click there (tap twice: double click)
 *   two-finger tap    right click there
 *   long press        then drag: hold the button down and drag (select, move windows)
 *   two fingers       scroll; pinch to zoom
 *   one finger        pan around while zoomed in; point (hover) when not
 */
final class ScreenView extends View {

    private static final long LONG_PRESS_MS = 450;
    private static final float PINCH_SLOP_DP = 24f;

    private final RemoteControl rc;
    private final float density, slop;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
    private final Paint pill = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint label = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Matrix matrix = new Matrix();
    private final Matrix inverse = new Matrix();
    private final RectF tmp = new RectF();
    private final ScaleGestureDetector scaler;

    private volatile Bitmap frame;
    private volatile boolean drawn = true;
    private String message, stats;

    private float zoom = 1f, panX, panY; // pan in view pixels, applied after the fit
    private float downX, downY, lastX, lastY, lastCx, lastCy, startCx, startCy, spanStart;
    private long downAt;
    private int maxPointers;
    private boolean moved, dragging, dragArmed, scrolling, zooming, recenter;

    private final Runnable longPress = this::onLongPress;

    private void onLongPress() {
        if (!moved && maxPointers == 1 && frame != null) {
            // the button goes down once the finger moves; a second finger first makes it a scroll
            dragArmed = true;
            performHapticFeedback(HapticFeedbackConstants.LONG_PRESS);
        }
    }

    ScreenView(Context c, RemoteControl rc) {
        super(c);
        this.rc = rc;
        density = getResources().getDisplayMetrics().density;
        slop = ViewConfiguration.get(c).getScaledTouchSlop();
        pill.setColor(0xB0000000);
        label.setColor(Color.WHITE);
        label.setTextSize(12.5f * getResources().getDisplayMetrics().scaledDensity);
        setBackgroundColor(Color.BLACK);
        setContentDescription("Computer screen");
        scaler = new ScaleGestureDetector(c, new ScaleGestureDetector.SimpleOnScaleGestureListener() {
            @Override
            public boolean onScale(ScaleGestureDetector d) {
                // A pinch wins over a scroll, even if the fingers drifted first.
                if (!zooming && Math.abs(d.getCurrentSpan() - spanStart) > PINCH_SLOP_DP * density) {
                    zooming = true;
                    if (scrolling) rc.scrollEnd();
                    scrolling = false;
                }
                if (zooming) zoomBy(d.getScaleFactor(), d.getFocusX(), d.getFocusY());
                return true;
            }
        });
    }

    // ------------------------------------------------------------ frames --

    /** From the stream thread: is the last picture on screen yet? */
    boolean ready() { return drawn; }

    void setFrame(Bitmap b) {
        drawn = false;
        frame = b;
        postInvalidateOnAnimation();
    }

    void setMessage(String m) {
        message = m;
        invalidate();
    }

    void setStats(String s) {
        stats = s;
        invalidate();
    }

    void resetZoom() {
        zoom = 1f;
        panX = panY = 0;
        invalidate();
    }

    @Override
    protected void onDraw(Canvas canvas) {
        Bitmap b = frame;
        if (b != null) {
            layoutMatrix(b);
            canvas.drawBitmap(b, matrix, paint);
        }
        drawn = true;
        if (message != null) {
            drawMessage(canvas, message);
            return;
        }
        String top = stats;
        if (top != null) {
            float w = label.measureText(top);
            float pad = 10 * density, h = 26 * density;
            float x = message != null ? (getWidth() - w) / 2 - pad : 8 * density;
            float y = message != null ? getHeight() / 2f - h / 2 : 8 * density;
            tmp.set(x, y, x + w + 2 * pad, y + h);
            canvas.drawRoundRect(tmp, h / 2, h / 2, pill);
            canvas.drawText(top, x + pad, y + h / 2 - (label.descent() + label.ascent()) / 2, label);
        }
    }

    /** A message in the middle, wrapped to the view's width (long ones used to run off both edges). */
    private void drawMessage(Canvas canvas, String text) {
        float pad = 14 * density;
        int max = (int) Math.max(1, Math.min(getWidth() - 48 * density, 520 * density) - 2 * pad);
        android.text.TextPaint tp = new android.text.TextPaint(label);
        android.text.StaticLayout layout = android.text.StaticLayout.Builder
                .obtain(text, 0, text.length(), tp, max)
                .setAlignment(android.text.Layout.Alignment.ALIGN_CENTER)
                .build();
        float w = 0;
        for (int i = 0; i < layout.getLineCount(); i++) w = Math.max(w, layout.getLineWidth(i));
        float h = layout.getHeight();
        float x = (getWidth() - w) / 2f - pad, y = (getHeight() - h) / 2f - pad;
        tmp.set(x, y, x + w + 2 * pad, y + h + 2 * pad);
        canvas.drawRoundRect(tmp, 16 * density, 16 * density, pill);
        canvas.save();
        canvas.translate((getWidth() - max) / 2f, y + pad);
        layout.draw(canvas);
        canvas.restore();
    }

    /** Fit the picture in the view, then apply the zoom and pan (kept inside the picture). */
    private void layoutMatrix(Bitmap b) {
        float fit = Math.min(getWidth() / (float) b.getWidth(), getHeight() / (float) b.getHeight());
        float s = fit * zoom;
        float w = b.getWidth() * s, h = b.getHeight() * s;
        float baseX = (getWidth() - w) / 2, baseY = (getHeight() - h) / 2;
        float maxX = Math.max(0, (w - getWidth()) / 2), maxY = Math.max(0, (h - getHeight()) / 2);
        panX = Math.max(-maxX, Math.min(maxX, panX));
        panY = Math.max(-maxY, Math.min(maxY, panY));
        matrix.setScale(s, s);
        matrix.postTranslate(baseX + panX, baseY + panY);
        matrix.invert(inverse);
    }

    private void zoomBy(float f, float fx, float fy) {
        float nz = Math.max(1f, Math.min(6f, zoom * f));
        f = nz / zoom;
        // keep the spot under the fingers where it is
        float cx = getWidth() / 2f + panX, cy = getHeight() / 2f + panY;
        panX += (cx - fx) * (f - 1);
        panY += (cy - fy) * (f - 1);
        zoom = nz;
        invalidate();
    }

    /** Move the computer's pointer to the spot under (x, y); false if that's off the picture. */
    private boolean point(float x, float y) {
        Bitmap b = frame;
        if (b == null) return false;
        layoutMatrix(b);
        float[] p = {x, y};
        inverse.mapPoints(p);
        float nx = p[0] / b.getWidth(), ny = p[1] / b.getHeight();
        if (nx < 0 || ny < 0 || nx > 1 || ny > 1) return false;
        rc.moveTo(nx, ny);
        return true;
    }

    // ----------------------------------------------------------- gestures --

    @SuppressLint("ClickableViewAccessibility")
    @Override
    public boolean onTouchEvent(MotionEvent e) {
        scaler.onTouchEvent(e);
        long now = SystemClock.uptimeMillis();
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                downX = lastX = e.getX();
                downY = lastY = e.getY();
                downAt = now;
                maxPointers = 1;
                moved = dragging = dragArmed = scrolling = zooming = false;
                handler.postDelayed(longPress, LONG_PRESS_MS);
                return true;

            case MotionEvent.ACTION_POINTER_DOWN:
                maxPointers = Math.max(maxPointers, e.getPointerCount());
                handler.removeCallbacks(longPress);
                dragArmed = false;
                lastCx = startCx = centroid(e, true);
                lastCy = startCy = centroid(e, false);
                spanStart = span(e);
                return true;

            case MotionEvent.ACTION_POINTER_UP:
                recenter = true;
                if (zooming) {
                    // keep panning the zoomed picture with the finger still down
                    maxPointers = 1;
                    moved = true;
                    int keep = e.getActionIndex() == 0 ? 1 : 0;
                    lastX = e.getX(keep);
                    lastY = e.getY(keep);
                }
                return true;

            case MotionEvent.ACTION_MOVE: {
                if (e.getPointerCount() >= 2) {
                    float cx = centroid(e, true), cy = centroid(e, false);
                    if (recenter) {
                        lastCx = cx;
                        lastCy = cy;
                        recenter = false;
                        return true;
                    }
                    float dx = cx - lastCx, dy = cy - lastCy;
                    lastCx = cx;
                    lastCy = cy;
                    if (zooming) {
                        panX += dx;
                        panY += dy;
                        invalidate();
                        return true;
                    }
                    if (!zooming && Math.abs(span(e) - spanStart) > PINCH_SLOP_DP * density) {
                        zooming = true;
                        if (scrolling) rc.scrollEnd();
                        scrolling = false;
                    }
                    if (zooming) return true; // the pinch detector handles the zoom
                    if (!scrolling && !moved && Math.hypot(cx - startCx, cy - startCy) < slop) return true;
                    if (!scrolling) point(startCx, startCy); // scroll what's under the fingers
                    moved = scrolling = true;
                    rc.scroll(-dx / density * 0.7f, -dy / density * 0.7f);
                    return true;
                }
                if (maxPointers > 1) return true;
                float x = e.getX(), y = e.getY();
                if (!moved && Math.hypot(x - downX, y - downY) < slop) return true;
                if (!moved) handler.removeCallbacks(longPress);
                moved = true;
                if (dragArmed) {
                    dragArmed = false;
                    dragging = true;
                    point(downX, downY);
                    rc.button("left", "down");
                }
                float dx = x - lastX, dy = y - lastY;
                lastX = x;
                lastY = y;
                if (dragging) {
                    point(x, y);
                } else if (zoom > 1.01f) {
                    panX += dx;
                    panY += dy;
                    invalidate();
                } else {
                    point(x, y); // hover: menus, tooltips
                }
                return true;
            }

            case MotionEvent.ACTION_UP:
                handler.removeCallbacks(longPress);
                if (dragging) {
                    point(e.getX(), e.getY());
                    rc.button("left", "up");
                    if (scrolling) rc.scrollEnd();
                } else if (dragArmed) {
                    if (point(downX, downY)) rc.button("left", "click"); // held without moving
                } else if (scrolling) {
                    rc.scrollEnd();
                } else if (!moved && !zooming && now - downAt < 400) {
                    if (maxPointers >= 2) {
                        if (point(startCx, startCy)) rc.button("right", "click");
                    } else if (point(e.getX(), e.getY())) {
                        rc.button("left", "click");
                    }
                    performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK);
                }
                dragging = dragArmed = scrolling = zooming = false;
                return true;

            case MotionEvent.ACTION_CANCEL:
                handler.removeCallbacks(longPress);
                if (dragging) rc.button("left", "up");
                if (scrolling) rc.scrollEnd();
                dragging = dragArmed = scrolling = zooming = false;
                return true;
        }
        return super.onTouchEvent(e);
    }

    private static float centroid(MotionEvent e, boolean x) {
        float s = 0;
        for (int i = 0; i < e.getPointerCount(); i++) s += x ? e.getX(i) : e.getY(i);
        return s / e.getPointerCount();
    }

    private static float span(MotionEvent e) {
        if (e.getPointerCount() < 2) return 0;
        return (float) Math.hypot(e.getX(0) - e.getX(1), e.getY(0) - e.getY(1));
    }
}
