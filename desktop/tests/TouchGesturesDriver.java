package com.notifybridge;

import java.util.*;

/** Plays finger traces through TouchGestures. In: "new W H EDGE RIM ids", "f TIME [id x y]…", "t TIME", "end". */
public final class TouchGesturesDriver {
    public static void main(String[] args) {
        Scanner in = new Scanner(System.in);
        TouchGestures g = null;
        List<String> out = new ArrayList<>();
        while (in.hasNextLine()) {
            String[] p = in.nextLine().trim().split(" ");
            switch (p[0]) {
                case "new":
                    g = new TouchGestures(d(p[1]), d(p[2]), d(p[3]), d(p[4]));
                    g.setActive(new HashSet<>(Arrays.asList(p[5].split(","))));
                    break;
                case "keys":
                    g.setKeys(p[1].contains("c"), p[1].contains("s"), p[1].contains("a"));
                    break;
                case "f": {
                    int n = (p.length - 2) / 3;
                    int[] ids = new int[n];
                    double[] x = new double[n], y = new double[n];
                    for (int i = 0; i < n; i++) {
                        ids[i] = Integer.parseInt(p[2 + 3 * i]);
                        x[i] = d(p[3 + 3 * i]);
                        y[i] = d(p[4 + 3 * i]);
                    }
                    out.addAll(g.frame(d(p[1]), ids, x, y));
                    if (n == 1 && !g.fired() && !g.holding(d(p[1]))) out.add("pointer");
                    break;
                }
                case "t":
                    out.addAll(g.ticked(d(p[1])));
                    break;
                default:
                    System.out.println(String.join(" ", out));
                    out.clear();
            }
        }
    }

    private static double d(String s) { return Double.parseDouble(s); }
}
