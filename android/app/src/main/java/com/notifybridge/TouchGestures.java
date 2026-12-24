package com.notifybridge;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Recognises the laptop touchpad's gestures on the phone: edges, corners, slides and
 * three to five fingers. A port of LaptopGestures/helper/touchpad.py, plus the three-
 * and four-finger gestures GNOME recognises on the laptop itself. The names (S01, E01…)
 * are the ones in LaptopGestures/catalog.js; what each does is chosen on the computer.
 *
 * Positions are millimetres from the top-left corner, times are seconds. No Android
 * classes, so desktop/tests can run it.
 *
 * Everything between the first finger landing and the last one lifting is one session,
 * judged by the most fingers it ever had.
 */
final class TouchGestures {

    static final String DRAG_BEGIN = "G16:begin", DRAG_END = "G16:end";

    private static final String LEFT = "left", RIGHT = "right", TOP = "top", BOTTOM = "bottom";
    private static final double SLIDE_START = 8, SLIDE_STEP = 4, SKIP = 20, CORNER_EXTRA = 3;
    private static final double SWIPE = 8, SWIPE_TIMEOUT = 2, STRIDE = 18;

    private static final class Touch {
        final double x0, y0, t0;
        double x, y, moved, stillX, stillY, stillSince;

        Touch(double x, double y, double t) {
            x0 = this.x = stillX = x;
            y0 = this.y = stillY = y;
            t0 = stillSince = t;
        }

        void move(double nx, double ny, double t) {
            x = nx;
            y = ny;
            moved = Math.max(moved, Math.hypot(x - x0, y - y0));
            if (Math.hypot(x - stillX, y - stillY) > 1.5) {
                stillX = x;
                stillY = y;
                stillSince = t;
            }
        }
    }

    private final double w, h, edge, rim, narrow, low;
    private Set<String> active = Collections.emptySet();
    private boolean ctrl, shift, alt;

    private final Map<Integer, Touch> touches = new HashMap<>();
    private final List<Touch> all = new ArrayList<>();
    private List<String> out = new ArrayList<>();
    private int most;
    private double start, lastDown, inward, slideFrom, pinch, spread, lastScale;
    private boolean done, fired, slid, pinching;
    private String cameFrom, slideEdge;
    // three and four fingers
    private double goneX, goneY, stepX, stepY;
    private boolean multiMoved, dragging;
    private int stepped;

    /** @param rim how close to the edge a swipe from it must start */
    TouchGestures(double width, double height, double edge, double rim) {
        w = width;
        h = height;
        this.edge = edge;
        this.rim = rim;
        // The distances suit a 113 x 78 mm touchpad; a phone is narrower
        narrow = Math.min(1, w / 100);
        low = Math.min(1, h / 78);
    }

    /** The gestures the computer has an action for; anything else is left to the usual clicks. */
    void setActive(Set<String> ids) {
        active = ids;
    }

    /** Keys held on the phone's key row, for the corners. */
    void setKeys(boolean ctrl, boolean shift, boolean alt) {
        this.ctrl = ctrl;
        this.shift = shift;
        this.alt = alt;
    }

    // --------------------------------------------------- for the touchpad --

    /** A gesture was recognised in this session: no click, no pointer movement. */
    boolean fired() { return fired; }

    /** Three fingers are moving a window; {@link #stepX} and stepY say how far since the last frame. */
    boolean dragging() { return dragging; }

    double stepX() { return stepX; }
    double stepY() { return stepY; }

    /** Three or more fingers have moved, so lifting them isn't a tap. */
    boolean multiMoved() { return multiMoved; }

    /** One finger landed in a strip that has gestures. */
    boolean atEdge() {
        if (most != 1 || all.isEmpty()) return false;
        for (String e : edges(all.get(0).x0, all.get(0).y0, edge)) if (inUse(e)) return true;
        return false;
    }

    /** It could still become an edge gesture, so the pointer waits. */
    boolean holding(double now) {
        if (done || !atEdge()) return false;
        if (slid) return true;
        Touch t = all.get(0);
        if (t.moved < 2) return true;
        double took = now - t.t0;
        if (cameFrom != null) return took <= 0.9;
        if (took > 0.6) return false;
        if (t.moved < 10) return true;
        for (String e : edges(t.x0, t.y0, edge)) {
            double in = in(e, t), side = side(e, t);
            if (side <= 0.7 * in || Math.abs(in) <= 0.4 * side) return true;
        }
        return false;
    }

    /** The two fingers down are a pinch with one of them resting at an edge (A08). */
    boolean edgePinch() {
        return active.contains("A08") && most == 2 && touches.size() == 2 && anchored() != null;
    }

    /** The touch turned out to be something else (pointing, dragging): recognise nothing more in it. */
    void giveUp() {
        done = true;
    }

    /** The system took the touch away. Returns DRAG_END if a window was being moved. */
    List<String> cancel() {
        out = new ArrayList<>();
        if (dragging) out.add(DRAG_END);
        touches.clear();
        all.clear();
        reset();
        return out;
    }

    // ------------------------------------------------------------- input --

    /** Every finger touching now. Returns the gestures this completes, as "ID" or "ID:detail". */
    List<String> frame(double now, int[] ids, double[] xs, double[] ys) {
        out = new ArrayList<>();
        stepX = stepY = 0;
        if (ids.length > 0 && all.isEmpty()) {
            reset();
            start = now;
        }
        int before = touches.size();
        touches.keySet().removeIf(id -> {
            for (int i : ids) if (i == id) return false;
            return true;
        });
        boolean lifted = touches.size() < before;
        int moving = 0;
        for (int i = 0; i < ids.length; i++) {
            Touch t = touches.get(ids[i]);
            if (t == null) {
                t = new Touch(xs[i], ys[i], now);
                touches.put(ids[i], t);
                all.add(t);
                lastDown = now;
            } else {
                stepX += xs[i] - t.x;
                stepY += ys[i] - t.y;
                moving++;
                t.move(xs[i], ys[i], now);
            }
        }
        if (moving > 0) {
            stepX /= moving;
            stepY /= moving;
        }
        if (touches.size() > most) {        // one more finger: count its movement from here
            most = touches.size();
            goneX = goneY = 0;
            spread = most >= 3 ? spread() : 0;
            lastScale = 1;
        }
        if (!touches.isEmpty()) {
            if (most >= 3) many(now, lifted);
            else moving(now);
            tick(now);
        } else if (!all.isEmpty()) {
            if (most >= 3) many(now, true);
            lifted(now);
            all.clear();
        }
        return out;
    }

    /** Holds that count while the finger is still down; call it now and then between frames. */
    List<String> ticked(double now) {
        out = new ArrayList<>();
        tick(now);
        return out;
    }

    private void reset() {
        most = stepped = 0;
        done = fired = slid = pinching = multiMoved = dragging = false;
        cameFrom = slideEdge = null;
        inward = pinch = spread = goneX = goneY = 0;
    }

    private boolean emit(String id, String detail) {
        if (!active.contains(id)) return false;
        fired = true;
        out.add(detail == null ? id : id + ":" + detail);
        return true;
    }

    // ---------------------------------------------------------- geometry --

    private List<String> edges(double x, double y, double e) {
        List<String> near = new ArrayList<>(2);
        if (x < e) near.add(LEFT);
        if (x > w - e) near.add(RIGHT);
        if (y < e) near.add(TOP);
        if (y > h - e) near.add(BOTTOM);
        return near;
    }

    private static boolean sideways(String e) {
        return e.equals(LEFT) || e.equals(RIGHT);
    }

    /** How far inward a touch went from an edge. */
    private static double in(String e, Touch t) {
        double dx = t.x - t.x0, dy = t.y - t.y0;
        return e.equals(LEFT) ? dx : e.equals(RIGHT) ? -dx : e.equals(TOP) ? dy : -dy;
    }

    private static double side(String e, Touch t) {
        return Math.abs(sideways(e) ? t.y - t.y0 : t.x - t.x0);
    }

    private static String opposite(String e) {
        return e.equals(LEFT) ? RIGHT : e.equals(RIGHT) ? LEFT : e.equals(TOP) ? BOTTOM : TOP;
    }

    private static int index(String e) {
        return e.equals(LEFT) ? 0 : e.equals(RIGHT) ? 1 : e.equals(TOP) ? 2 : 3;
    }

    private static String from(String e) { return "E0" + (1 + 2 * index(e)); }
    private static String to(String e) { return "E0" + (2 + 2 * index(e)); }
    private static String hold(String e) { return index(e) == 0 ? "E09" : "E" + (9 + index(e)); }

    private static String slide(String e, boolean forward) {     // forward: down, or right
        switch (index(e)) {
            case 0: return forward ? "S04" : "S03";
            case 1: return forward ? "S02" : "S01";
            case 2: return forward ? "S05" : "S06";
            default: return forward ? "S07" : "S08";
        }
    }

    /** Whether anything along this edge is set to do something. */
    boolean inUse(String e) {
        if (active.contains(from(e)) || active.contains(hold(e)) || active.contains(slide(e, true))
                || active.contains(slide(e, false)) || active.contains("E13")
                || active.contains("E14") || active.contains("E15")) return true;
        return e.equals(BOTTOM) && (active.contains("S09") || active.contains("S10") || active.contains("S11"));
    }

    private double spread() {
        double cx = 0, cy = 0, sum = 0;
        for (Touch t : touches.values()) {
            cx += t.x / touches.size();
            cy += t.y / touches.size();
        }
        for (Touch t : touches.values()) sum += Math.hypot(t.x - cx, t.y - cy);
        return Math.max(1, sum / touches.size());
    }

    // --------------------------------------------------- one and two fingers --

    private void moving(double now) {
        if (done) return;
        if (most == 2) {
            if (touches.size() == 2) pinchAtEdge();
            return;
        }
        Touch t = all.get(0);
        sliding(t);
        if (slid) return;
        for (String e : edges(t.x0, t.y0, rim)) {
            double in = in(e, t), side = side(e, t);
            double need = sideways(e) ? 25 * narrow : 18 * low;
            if (cameFrom == null && in >= need && side <= 0.5 * in && now - t.t0 <= 0.6) cameFrom = e;
            if (e.equals(cameFrom)) inward = Math.max(inward, in);
        }
    }

    /** Along an edge, never leaving its strip: a step every few millimetres. */
    private void sliding(Touch t) {
        if (slideEdge == null) {
            for (String e : edges(t.x0, t.y0, edge)) {
                double along = side(e, t);
                if (along >= SLIDE_START && Math.abs(in(e, t)) <= 0.3 * along) {
                    slideEdge = e;
                    slideFrom = sideways(e) ? t.y0 : t.x0;
                    slid = true;
                    break;
                }
            }
            if (slideEdge == null) return;
        }
        String e = slideEdge;
        double depth = e.equals(LEFT) ? t.x : e.equals(RIGHT) ? w - t.x : e.equals(TOP) ? t.y : h - t.y;
        if (depth > edge + 4) {             // wandered off into the middle: ordinary pointing
            done = true;
            return;
        }
        double gone = (sideways(e) ? t.y : t.x) - slideFrom;
        if (e.equals(BOTTOM)) {             // one track per swipe
            if (Math.abs(gone) < SKIP) return;
            done = true;
            emit(slide(e, gone > 0), null);
            return;
        }
        int steps = (int) (Math.abs(gone) / SLIDE_STEP);
        slideFrom += steps * SLIDE_STEP * Math.signum(gone);
        for (int i = 0; i < steps; i++) emit(slide(e, gone > 0), null);
    }

    /** The finger resting at the left, right or top edge while the other one moves, or null. */
    private Touch anchored() {
        Touch a = all.get(0), b = all.get(1);
        if (all.size() != 2 || Math.abs(a.t0 - b.t0) > 0.25) return null;
        for (int i = 0; i < 2; i++) {
            Touch anchor = i == 0 ? a : b, other = i == 0 ? b : a;
            List<String> near = edges(anchor.x0, anchor.y0, edge);
            near.remove(BOTTOM);
            if (!near.isEmpty() && anchor.moved < 4 && edges(other.x0, other.y0, edge).isEmpty()) return anchor;
        }
        return null;
    }

    private void pinchAtEdge() {
        Touch anchor = anchored();
        if (anchor == null) return;
        Touch other = all.get(0) == anchor ? all.get(1) : all.get(0);
        double far = Math.hypot(anchor.x - other.x, anchor.y - other.y);
        if (!pinching) {
            pinching = true;
            pinch = far;
        } else if (Math.abs(far - pinch) >= 12 * narrow) {
            emit("A08", far > pinch ? "in" : "out");
            pinch = far;
        }
    }

    private void tick(double now) {
        if (done || slid || most != 1 || touches.isEmpty()) return;
        Touch t = all.get(0);
        if (cameFrom != null) {
            if (now - t.stillSince >= 0.45 && in(cameFrom, t) > inward - 6) done = emit("E14", cameFrom);
        } else if (t.moved < 2 && now - t.t0 >= 0.8 && edges(t.x0, t.y0, edge).isEmpty()) {
            done = emit("P09", null);
        }
    }

    // ------------------------------------------------- three to five fingers --

    private void many(double now, boolean lifted) {
        if (done) return;
        if (!lifted) {
            goneX += stepX;
            goneY += stepY;
            double far = 0;
            for (Touch t : touches.values()) far = Math.max(far, t.moved);
            if (!multiMoved && far > 2) {
                multiMoved = true;
                // Rested first, then moved: the window in front comes along
                if (most == 3 && now - lastDown >= 0.3 && active.contains("G16")) {
                    dragging = fired = true;
                    out.add(DRAG_BEGIN);
                }
            }
            if (dragging) return;
            double scale = lastScale = spread() / spread;
            if (most == 5 && scale < 0.7) done = emit("A12", null);
            else if (most == 4 && active.contains("steps") && scale > 0.8 && scale < 1.2) steps();
            return;
        }
        // The first finger to lift ends it
        if (!multiMoved) return;            // a tap or a hold: decided when all have lifted
        done = true;
        if (dragging) {
            dragging = false;
            out.add(DRAG_END);
            return;
        }
        if (most > 4 || stepped != 0) return;
        if (most == 4 && lastScale < 0.75) {
            emit("G17", null);
            return;
        }
        if (most == 4 && lastScale > 1.3) {
            emit("G18", null);
            return;
        }
        double ax = Math.abs(goneX), ay = Math.abs(goneY);
        if (Math.max(ax, ay) < SWIPE || now - start > SWIPE_TIMEOUT) return;
        boolean flat = ax >= ay;
        if (flat && most == 4 && active.contains("steps")) return;      // turned back on purpose
        int way = flat ? (goneX < 0 ? 2 : 3) : (goneY < 0 ? 0 : 1);     // up, down, left, right
        emit("G" + ((most == 3 ? 12 : 19) + way), null);
    }

    /** A long four-finger swipe passes several workspaces; turning back returns. */
    private void steps() {
        double far = Math.abs(goneX);
        if (stepped == 0 && far <= Math.abs(goneY)) return;
        double past = far - SWIPE;
        int want = past < 0 ? 0 : (int) Math.signum(goneX) * (1 + (int) (past / STRIDE));
        if (Math.abs(want) < Math.abs(stepped) && want * stepped >= 0
                && far > SWIPE + (Math.abs(stepped) - 1) * STRIDE - SWIPE * 0.6) return;   // a trembling finger
        for (; stepped < want; stepped++) emit("G22", null);
        for (; stepped > want; stepped--) emit("G21", null);
    }

    // ----------------------------------------------------------- lifting --

    private void lifted(double now) {
        if (done || slid) return;
        double took = now - start;
        if (most >= 3) {
            boolean still = all.size() == most;
            for (Touch t : all) still &= t.moved < 3;
            if (!still || multiMoved) return;
            if (most <= 4 && took <= 0.25) emit(most == 3 ? "P07" : "A11", null);
            else if (most == 3 && now - lastDown >= 0.7) emit("A10", null);
            return;
        }
        if (most == 2) {
            if (all.size() != 2) return;
            Touch a = all.get(0), b = all.get(1);
            List<String> shared = edges(a.x0, a.y0, edge);
            shared.retainAll(edges(b.x0, b.y0, edge));
            shared.remove(BOTTOM);
            if (!shared.isEmpty() && Math.max(a.moved, b.moved) < 2 && Math.abs(a.t0 - b.t0) < 0.3
                    && took >= 0.7 && took <= 2) emit("A09", null);
            return;
        }
        Touch t = all.get(0);
        List<String> started = edges(t.x0, t.y0, edge), ended = edges(t.x, t.y, edge);
        if (t.moved < 2 && took <= 0.5) {
            List<String> near = edges(t.x0, t.y0, edge + CORNER_EXTRA);
            boolean top = near.contains(TOP), left = near.contains(LEFT);
            if ((top || near.contains(BOTTOM)) && (left || near.contains(RIGHT))) {
                int n = (top ? 1 : 3) + (left ? 0 : 1);
                String id = shift ? "T09" : alt ? "T10" : "T0" + (ctrl ? n + 4 : n);
                emit(id, (top ? TOP : BOTTOM) + "-" + (left ? LEFT : RIGHT));
                return;
            }
        }
        if (started.contains(BOTTOM) && t.moved < 2 && took <= 0.25) {
            int third = Math.min(2, (int) (3 * t.x0 / w));
            emit(third == 0 ? "S09" : third == 1 ? "S10" : "S11", null);
            return;
        }
        if (!started.isEmpty() && t.moved < 2 && took >= 0.8 && took <= 2) {
            emit(hold(started.get(0)), started.get(0));
            return;
        }
        if (cameFrom != null) {
            double in = in(cameFrom, t);
            // Taken back, wandered off, or it turned into ordinary pointing
            if (in < inward - 8 || side(cameFrom, t) > 0.6 * in || took > 0.9) return;
            emit(ended.contains(opposite(cameFrom)) ? "E15" : from(cameFrom), cameFrom);
            return;
        }
        for (String e : ended) {
            double outward = in(opposite(e), t), side = side(opposite(e), t);
            double need = sideways(e) ? 45 * narrow : 32 * low;
            if (!started.contains(e) && outward >= need && side <= 0.25 * outward && took <= 0.3) {
                emit(to(e), null);
                return;
            }
        }
    }
}
