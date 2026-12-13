"""PhoneLink design system.

One place for the palette (light and dark), the application stylesheet and the
small composable widgets the workspaces are built from. Everything else in the
desktop UI should use these helpers rather than inventing its own styling, so
the whole suite keeps one visual language.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

# Design tokens. The look follows the conventions of vivo's Office Kit (a
# device-centred home, a slim icon rail, colourful round feature icons, a soft
# blue gradient canvas and pill-shaped primary buttons). The values are
# PhoneLink's own; no vivo artwork, logo or name is used.
LIGHT = {
    "bg": "#F3F5FA",
    "grad_a": "#E6EDFF",
    "grad_b": "#F4F6FB",
    "grad_c": "#F6F2FF",
    "surface": "#FFFFFF",
    "surface_alt": "#F8F9FC",
    "surface_sunken": "#F0F2F7",
    "surface_hover": "#FFFFFF",
    "surface_glass": "rgba(255, 255, 255, 0.62)",
    "text": "#1B1D22",
    "text_dim": "#858A96",
    "border": "#E7EAF0",
    "accent": "#415FFF",
    "accent_hover": "#3350F0",
    "accent_soft": "#ECEFFF",
    "accent_text": "#FFFFFF",
    "accent_glow": "rgba(65, 95, 255, 0.30)",
    "success": "#17A35A",
    "success_soft": "#E5F7EC",
    "warning": "#C27A00",
    "warning_soft": "#FFF4E0",
    "error": "#E5484D",
    "error_soft": "#FDECEC",
    "shadow": "rgba(42, 62, 128, 0.08)",
    "shadow_strong": "rgba(42, 62, 128, 0.16)",
    "hero_start": "#EEF2FF",
    "hero_end": "#F6F1FF",
    "phone_shell": "#1C1F26",
    "wall_a": "#5F86FF",
    "wall_b": "#8C6BFF",
    "wall_c": "#FF9CC6",
}

# Dark follows iOS dark mode: pure black canvas, #1C1C1E grouped cards on top,
# #2C2C2E for raised controls, hairline separators, no shadows, and Apple's
# system colours (blue #0A84FF, green #30D158, orange #FF9F0A, red #FF453A).
DARK = {
    "bg": "#000000",
    "grad_a": "#000000",
    "grad_b": "#000000",
    "grad_c": "#000000",
    "surface": "#1C1C1E",
    "surface_alt": "#2C2C2E",
    "surface_sunken": "#2C2C2E",
    "surface_hover": "#2C2C2E",
    "surface_glass": "rgba(28, 28, 30, 0.82)",
    "text": "#FFFFFF",
    "text_dim": "#98989F",
    "border": "#38383A",
    "accent": "#0A84FF",
    "accent_hover": "#409CFF",
    "accent_soft": "rgba(10, 132, 255, 0.20)",
    "accent_text": "#FFFFFF",
    "accent_glow": "rgba(0, 0, 0, 0)",
    "success": "#30D158",
    "success_soft": "rgba(48, 209, 88, 0.18)",
    "warning": "#FF9F0A",
    "warning_soft": "rgba(255, 159, 10, 0.18)",
    "error": "#FF453A",
    "error_soft": "rgba(255, 69, 58, 0.18)",
    "shadow": "rgba(0, 0, 0, 0)",
    "shadow_strong": "rgba(0, 0, 0, 0)",
    "hero_start": "#1C1C1E",
    "hero_end": "#1C1C1E",
    "phone_shell": "#3A3A3C",
    "wall_a": "#0A84FF",
    "wall_b": "#5E5CE6",
    "wall_c": "#BF5AF2",
}

# Feature colours: each module has its own round, gradient icon.
HUES = {
    "blue": ("#6C95FF", "#3E5BFF"),
    "indigo": ("#8B8CFF", "#5A4CF2"),
    "purple": ("#B58CFF", "#8155F0"),
    "pink": ("#FF8DB5", "#F0517F"),
    "red": ("#FF8A7A", "#EE4B44"),
    "orange": ("#FFB46A", "#FF7A35"),
    "amber": ("#FFD35C", "#F5A20F"),
    "green": ("#5FDB95", "#18B067"),
    "teal": ("#42D9C8", "#0FA6B2"),
    "cyan": ("#5CCBFF", "#1F8FF2"),
}

_HUE_CSS = "".join(
    ".pl-hue-%s {{ background-image: linear-gradient(145deg, %s 0%%, %s 100%%); }}\n"
    % (name, a, b) for name, (a, b) in HUES.items())

_CSS = """
/* Native controls (switches, checks, focus rings, links) use the PhoneLink accent. */
@define-color accent_bg_color {accent};
@define-color accent_color {accent};
@define-color accent_fg_color #FFFFFF;

/* ------------------------------------------------------------------ canvas */
window.pl-root {{
    background-color: {bg};
    background-image: linear-gradient(160deg, {grad_a} 0%, {grad_b} 42%, {grad_c} 100%);
    color: {text};
}}
headerbar.pl-headerbar {{
    background: transparent;
    box-shadow: none;
    border: none;
    min-height: 52px;
}}
.pl-content, .pl-content > scrolledwindow, .pl-content viewport,
.pl-content scrolledwindow > viewport {{
    background: transparent;
}}
.pl-brand-name {{
    font-size: 15px;
    font-weight: 800;
    letter-spacing: -0.2px;
}}
.pl-brand-sub {{
    font-size: 11px;
    color: {text_dim};
}}
.pl-header-chip {{
    background-color: {surface_glass};
    border-radius: 999px;
    padding: 2px 4px 2px 10px;
}}
.pl-header-chip dropdown > button, .pl-header-chip combobox > box > button,
.pl-header-chip button.combo {{
    background: transparent;
    box-shadow: none;
    border: none;
}}

/* -------------------------------------------------------------- icon rail */
.pl-sidebar {{
    background: transparent;
}}
.pl-rail {{
    padding: 6px 10px 12px 10px;
}}
.pl-rail-item {{
    background: transparent;
    border: none;
    box-shadow: none;
    border-radius: 14px;
    padding: 6px 2px 7px 2px;
    margin: 2px 0;
    color: {text_dim};
    transition: background-color 120ms ease, color 120ms ease;
}}
.pl-rail-item:hover {{
    background-color: {surface_glass};
    color: {text};
}}
.pl-rail-icon {{
    border-radius: 12px;
    min-width: 40px;
    min-height: 34px;
    transition: background-color 120ms ease;
}}
.pl-rail-item:checked {{
    color: {accent};
    background: transparent;
}}
.pl-rail-item:checked .pl-rail-icon {{
    background-color: {accent};
    color: {accent_text};
    box-shadow: 0 4px 12px {accent_glow};
}}
.pl-rail-label {{
    font-size: 11px;
    font-weight: 600;
}}
.pl-rail-item:checked .pl-rail-label {{
    font-weight: 700;
}}
/* the nav-item class is still used by older code paths */
.pl-nav-item {{
    background: transparent;
    border: none;
    box-shadow: none;
}}

/* ------------------------------------------------------------------- page */
.pl-page {{
    background: transparent;
}}
.pl-page-title {{
    font-size: 24px;
    font-weight: 700;
    letter-spacing: -0.4px;
    color: {text};
}}
.pl-page-sub {{
    font-size: 13px;
    color: {text_dim};
}}
.pl-section-title {{
    font-size: 14px;
    font-weight: 700;
    color: {text};
}}
.pl-dim {{
    color: {text_dim};
}}
.pl-skeleton {{
    background-color: {surface_alt};
    border-radius: 7px;
    min-height: 13px;
}}
.pl-mono {{
    font-family: monospace;
    font-size: 11px;
}}

/* ------------------------------------------------------------------- cards */
.pl-card {{
    background-color: {surface};
    border-radius: 20px;
    box-shadow: 0 2px 12px {shadow};
}}
.pl-card-pad {{
    padding: 18px;
}}
.pl-card-flat {{
    background-color: {surface};
    border: 1px solid {border};
    border-radius: 14px;
}}
.pl-hero {{
    border-radius: 24px;
    background-color: {surface};
    background-image: linear-gradient(135deg, {hero_start} 0%, {hero_end} 100%);
    box-shadow: 0 2px 12px {shadow};
}}
.pl-stage {{
    background-color: {surface};
    background-image: linear-gradient(180deg, {hero_start} 0%, {surface} 58%);
    border-radius: 26px;
    box-shadow: 0 4px 20px {shadow};
    padding: 26px 22px 22px 22px;
}}
.pl-device-shell {{
    background-color: {phone_shell};
    border-radius: 34px;
    padding: 6px;
    box-shadow: 0 18px 36px {shadow_strong};
}}
.pl-device-screen {{
    background-image: linear-gradient(160deg, {hero_start} 0%, {hero_end} 100%);
    border-radius: 28px;
}}
.pl-wall {{
    background-image: linear-gradient(162deg, {wall_a} 0%, {wall_b} 58%, {wall_c} 100%);
    border-radius: 28px;
    color: #FFFFFF;
}}
.pl-wall label {{
    color: #FFFFFF;
}}
.pl-wall label.pl-pill {{
    background-color: rgba(255, 255, 255, 0.24);
    color: #FFFFFF;
}}
.pl-wall-off {{
    background-image: linear-gradient(162deg, #6B7280 0%, #4B5262 100%);
}}
.pl-punch {{
    background-color: #0B0C10;
    border-radius: 999px;
    min-width: 9px;
    min-height: 9px;
}}
.pl-wall-time {{
    font-size: 38px;
    font-weight: 300;
    letter-spacing: -1px;
}}
.pl-wall-time-sm {{
    font-size: 24px;
    font-weight: 300;
}}
.pl-wall-date {{
    font-size: 11px;
    font-weight: 600;
    opacity: 0.9;
}}
.pl-wall-app {{
    background-color: rgba(255, 255, 255, 0.28);
    border-radius: 9px;
    min-width: 26px;
    min-height: 26px;
}}
.pl-device-name {{
    font-size: 21px;
    font-weight: 700;
    letter-spacing: -0.3px;
}}
.pl-quick {{
    background-color: {surface};
    border: none;
    border-radius: 16px;
    padding: 13px;
    box-shadow: 0 2px 10px {shadow};
    transition: box-shadow 140ms ease, background-color 140ms ease;
}}
.pl-quick:hover {{
    background-color: {surface_hover};
    box-shadow: 0 6px 18px {shadow_strong};
}}
.pl-ftile {{
    background-color: {surface};
    border: none;
    border-radius: 20px;
    padding: 16px 14px 14px 14px;
    box-shadow: 0 2px 10px {shadow};
    transition: box-shadow 140ms ease, background-color 140ms ease;
}}
.pl-ftile:hover {{
    background-color: {surface_hover};
    box-shadow: 0 8px 22px {shadow_strong};
}}
.pl-ftile-title {{
    font-size: 13.5px;
    font-weight: 700;
    color: {text};
}}
.pl-ftile-sub {{
    font-size: 11.5px;
    color: {text_dim};
}}
.pl-hue {{
    border-radius: 999px;
    color: #FFFFFF;
}}
.pl-hue image {{
    color: #FFFFFF;
}}
.pl-tile {{
    border-radius: 12px;
    min-width: 38px;
    min-height: 38px;
}}
.pl-tile-accent {{ background-color: {accent_soft}; color: {accent}; }}
.pl-tile-good {{ background-color: {success_soft}; color: {success}; }}
.pl-tile-warn {{ background-color: {warning_soft}; color: {warning}; }}
.pl-tile-error {{ background-color: {error_soft}; color: {error}; }}
/* List icons: a vivid rounded square with a white glyph (Office Kit / iOS Settings). */
.pl-tile.pl-tile-solid {{
    border-radius: 10px;
    color: #FFFFFF;
}}
.pl-tile.pl-tile-solid image {{
    color: #FFFFFF;
}}

/* -------------------------------------------------------------- indicators */
.pl-pill {{
    border-radius: 999px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 700;
}}
.pl-pill-good {{ background-color: {success_soft}; color: {success}; }}
.pl-pill-warn {{ background-color: {warning_soft}; color: {warning}; }}
.pl-pill-off {{ background-color: {surface_sunken}; color: {text_dim}; }}
.pl-pill-accent {{ background-color: {accent_soft}; color: {accent}; }}
.pl-dot {{
    border-radius: 999px;
    min-width: 8px;
    min-height: 8px;
}}
.pl-dot-good {{ background-color: {success}; }}
.pl-dot-warn {{ background-color: {warning}; }}
.pl-dot-off {{ background-color: {text_dim}; }}
.pl-stat-label {{
    font-size: 11px;
    font-weight: 600;
    color: {text_dim};
}}
.pl-stat-value {{
    font-size: 15px;
    font-weight: 700;
    color: {text};
}}
.pl-stat-cell {{
    background-color: {surface_alt};
    border-radius: 14px;
    padding: 10px 12px;
}}
.pl-meter {{
    border-radius: 999px;
    min-height: 6px;
    background-color: {surface_sunken};
}}
.pl-meter-fill {{
    border-radius: 999px;
    background-color: {accent};
}}

/* ------------------------------------------------------------- containers */
.pl-toolbar {{
    background-color: {surface};
    border-radius: 16px;
    padding: 7px;
    box-shadow: 0 2px 10px {shadow};
}}
.pl-panel {{
    background-color: {surface};
    border-radius: 20px;
    box-shadow: 0 2px 12px {shadow};
}}
.pl-panel-head {{
    padding: 16px 18px 8px 18px;
}}
.pl-row {{
    padding: 9px 14px;
    border-radius: 12px;
}}
.pl-row:hover {{
    background-color: {surface_alt};
}}
.pl-row-active {{
    background-color: {accent_soft};
}}
.pl-row-active:hover {{
    background-color: {accent_soft};
}}
.pl-sep {{
    background-color: {border};
    min-height: 1px;
}}
.pl-empty {{
    padding: 26px 18px;
}}
.pl-empty-title {{
    font-size: 14px;
    font-weight: 700;
    color: {text};
}}
.pl-thumb {{
    border-radius: 12px;
    background-color: {surface_sunken};
}}
.pl-alert {{
    border-radius: 14px;
    padding: 12px 14px;
    background-color: {warning_soft};
    color: {warning};
}}
.pl-alert-error {{
    background-color: {error_soft};
    color: {error};
}}
.pl-alert-info {{
    background-color: {accent_soft};
    color: {accent};
}}
.pl-code {{
    font-family: monospace;
    font-size: 10.5px;
    background-color: {surface_sunken};
    border-radius: 10px;
    padding: 8px;
    color: {text_dim};
}}
.pl-hero-metric {{
    font-size: 21px;
    font-weight: 800;
    color: {text};
}}

/* ---------------------------------------------------------------- buttons */
/* Primary actions are vivid pills in the PhoneLink accent. */
button.suggested-action {{
    background-color: {accent};
    background-image: none;
    color: {accent_text};
    border-radius: 999px;
    padding: 7px 18px;
    font-weight: 700;
    box-shadow: 0 4px 12px {accent_glow};
}}
button.suggested-action:hover {{
    background-color: {accent_hover};
}}
button.suggested-action:disabled {{
    background-color: {surface_sunken};
    color: {text_dim};
    box-shadow: none;
}}
button.pl-soft {{
    background-color: {accent_soft};
    color: {accent};
    border-radius: 999px;
    padding: 7px 16px;
    font-weight: 700;
    box-shadow: none;
}}
button.pl-soft:hover {{
    background-color: alpha({accent}, 0.18);
}}
button.pl-soft:disabled {{
    background-color: {surface_sunken};
    color: {text_dim};
}}
button.destructive-action {{
    background-color: {error_soft};
    color: {error};
    border-radius: 999px;
}}
button.destructive-action:hover {{
    background-color: {error};
    color: #FFFFFF;
}}
/* Plain (non-flat) buttons: light surfaces instead of grey slabs. */
.pl-page button:not(.flat):not(.suggested-action):not(.destructive-action):not(.pl-soft):not(.pl-quick):not(.pl-ftile):not(.pl-rail-item):not(.image-button):not(.toggle) {{
    background-color: {surface_alt};
    border-radius: 12px;
}}
.pl-page button:not(.flat):not(.suggested-action):not(.destructive-action):not(.pl-soft):not(.pl-quick):not(.pl-ftile):not(.pl-rail-item):not(.image-button):not(.toggle):hover {{
    background-color: {accent_soft};
}}
.pl-page togglebutton, .pl-page button.toggle {{
    border-radius: 12px;
}}
.pl-page button.toggle:checked {{
    background-color: {accent_soft};
    color: {accent};
}}
.pl-page entry, .pl-page searchentry, .pl-page spinbutton, .pl-page dropdown > button,
.pl-page textview {{
    border-radius: 12px;
}}
.pl-page entry, .pl-page searchentry, .pl-page spinbutton {{
    background-color: {surface_sunken};
}}
.pl-page entry:focus-within, .pl-page searchentry:focus-within {{
    background-color: {surface};
    box-shadow: inset 0 0 0 2px alpha({accent}, 0.55);
}}
.pl-crumb {{
    color: {text_dim};
    font-size: 12px;
    font-family: monospace;
}}
.pl-overline {{
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.6px;
    color: {text_dim};
}}
toast {{
    border-radius: 999px;
}}
/* libadwaita preference lists become soft white cards, like every other surface. */
.pl-page list.boxed-list, .pl-page list.content {{
    background-color: {surface};
    border: none;
    border-radius: 18px;
    box-shadow: 0 2px 12px {shadow};
}}
.pl-page list.boxed-list > row, .pl-page list.content > row {{
    border-color: {border};
}}
.pl-page list.boxed-list > row:first-child {{
    border-top-left-radius: 18px;
    border-top-right-radius: 18px;
}}
.pl-page list.boxed-list > row:last-child {{
    border-bottom-left-radius: 18px;
    border-bottom-right-radius: 18px;
}}
/* Inside a panel the list is already on a card: no second shadow. */
.pl-panel list.boxed-list {{
    box-shadow: none;
    background-color: {surface_alt};
}}

""" + _HUE_CSS


def css_for(tokens):
    """The stylesheet for one palette."""
    return _CSS.format(**tokens)


def install(display=None, style_manager=None):
    """Apply the palette for the current colour scheme and keep it in sync."""
    display = display or Gdk.Display.get_default()
    if display is None:
        return None
    style_manager = style_manager or Adw.StyleManager.get_default()
    provider = Gtk.CssProvider()

    def apply(*_args):
        tokens = DARK if style_manager.get_dark() else LIGHT
        provider.load_from_string(css_for(tokens))

    apply()
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    style_manager.connect("notify::dark", apply)
    return provider


DEFAULT_SCHEME = "light"


def color_scheme(choice):
    """The libadwaita scheme for a saved choice. Light and Dark are forced:
    PREFER_LIGHT still turns dark when the desktop prefers dark."""
    return {
        "light": Adw.ColorScheme.FORCE_LIGHT,
        "dark": Adw.ColorScheme.FORCE_DARK,
        "system": Adw.ColorScheme.DEFAULT,
    }.get(choice, Adw.ColorScheme.FORCE_LIGHT)


def saved_scheme():
    """The colour scheme chosen in Settings, or light. Read-only: never creates the database."""
    try:
        import sqlite3
        import hub
        with sqlite3.connect(f"file:{hub.WORKSPACE_DB}?mode=ro", uri=True) as database:
            row = database.execute(
                "SELECT value FROM preferences WHERE key = 'color_scheme'").fetchone()
        if row and row[0] in ("light", "dark", "system"):
            return row[0]
    except Exception:  # noqa: BLE001 - no database yet, or unreadable: use the default
        pass
    return DEFAULT_SCHEME


def apply_saved_scheme():
    """For PhoneLink's separate windows (mirror, camera, collab): same scheme as the suite."""
    Adw.StyleManager.get_default().set_color_scheme(color_scheme(saved_scheme()))


def down(scheme):
    """Pick a palette explicitly (used by the Settings appearance switch)."""
    return DARK if scheme == "dark" else LIGHT


# --------------------------------------------------------------------- blocks
def label(text, css=None, wrap=False, selectable=False):
    widget = Gtk.Label(
        label=text,
        xalign=0,
        wrap=wrap,
        selectable=selectable,
        css_classes=[css] if css else [],
    )
    return widget


_TONE_HUES = {"good": "green", "warn": "orange", "error": "red"}
# What an icon shows decides its colour, so a list reads like a settings screen.
_ICON_HUES = (
    ("record", "red"), ("camera", "red"), ("error", "red"),
    ("pause", "orange"), ("folder", "orange"), ("warning", "orange"), ("calendar", "orange"),
    ("monitor", "green"), ("stat", "green"), ("performance", "green"), ("photo", "green"), ("image", "green"),
    ("ok", "green"), ("security", "green"), ("lock", "green"), ("battery", "green"),
    ("fullscreen", "cyan"), ("display", "cyan"), ("network", "cyan"), ("wireless", "cyan"),
    ("mouse", "teal"), ("input", "teal"), ("paste", "teal"), ("clipboard", "teal"),
    ("audio", "purple"), ("music", "purple"), ("send", "purple"), ("mail", "purple"),
    ("notification", "pink"), ("bell", "pink"), ("heart", "pink"),
    ("text", "amber"), ("note", "amber"), ("star", "amber"),
    ("bluetooth", "blue"), ("phone", "blue"), ("computer", "indigo"), ("system", "indigo"),
)
_FALLBACK_HUES = ("blue", "indigo", "purple", "teal", "cyan", "orange", "pink", "green")


def tile_hue(icon_name, tone="accent"):
    """The colour of a list icon: state tones keep their meaning, the rest by subject."""
    if tone in _TONE_HUES:
        return _TONE_HUES[tone]
    name = icon_name or ""
    for key, hue in _ICON_HUES:
        if key in name:
            return hue
    return _FALLBACK_HUES[sum(map(ord, name)) % len(_FALLBACK_HUES)]


def icon_tile(icon_name, tone="accent", pixel=20, size=38):
    box = Gtk.Box(
        css_classes=["pl-tile", f"pl-tile-{tone}", "pl-tile-solid",
                     f"pl-hue-{tile_hue(icon_name, tone)}"],
        width_request=size,
        height_request=size,
        halign=Gtk.Align.CENTER,
        valign=Gtk.Align.CENTER,
    )
    # The glyph centred in the tile. hexpand/vexpand are set explicitly on the
    # tile so the centred image doesn't make the tile (or its row) stretch.
    box.set_hexpand(False)
    box.set_vexpand(False)
    box.append(Gtk.Image(icon_name=icon_name, pixel_size=pixel, hexpand=True, vexpand=True,
                         halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER))
    return box


def hue_icon(icon_name, hue="blue", size=46, pixel=22):
    """A round gradient icon in one of the feature colours (HUES)."""
    # hexpand/vexpand explicitly off: the centred image would otherwise make
    # the round icon (and the row holding it) stretch across the window.
    box = Gtk.Box(css_classes=["pl-hue", f"pl-hue-{hue if hue in HUES else 'blue'}"],
                  width_request=size, height_request=size, hexpand=False, vexpand=False,
                  halign=Gtk.Align.START, valign=Gtk.Align.CENTER)
    image = Gtk.Image(icon_name=icon_name, pixel_size=pixel, hexpand=True, vexpand=True,
                      halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
    box.append(image)
    return box


def feature_tile(title, subtitle, icon_name, hue, on_click=None, width=176):
    """An Office Kit-style feature card: round colour icon, name, one line."""
    tile = Gtk.Button(css_classes=["pl-ftile"], tooltip_text=title)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    body.append(hue_icon(icon_name, hue))
    name = Gtk.Label(label=title, xalign=0, ellipsize=3, margin_top=8,
                     css_classes=["pl-ftile-title"])
    body.append(name)
    body.append(Gtk.Label(label=subtitle, xalign=0, ellipsize=3,
                          css_classes=["pl-ftile-sub"]))
    tile.set_child(body)
    tile.set_size_request(width, -1)
    if on_click is not None:
        tile.connect("clicked", on_click)
    return tile


def phone_mockup(width=176, height=352, caption=""):
    """An original drawn phone with a live lock screen, used wherever a phone is shown.

    Tall phones show a clock and date (updated every 20 s while the widget
    lives) and an app dock. ``.slot`` is a box above the caption for callers'
    own labels, ``.caption`` the bottom line, and ``.set_online(bool)`` greys
    the wallpaper out while the phone is away.
    """
    shell = Gtk.Box(css_classes=["pl-device-shell"], width_request=width,
                    height_request=height, halign=Gtk.Align.CENTER,
                    valign=Gtk.Align.CENTER, hexpand=False, vexpand=False)
    wall = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                   css_classes=["pl-wall"], hexpand=True, vexpand=True)
    wall.append(Gtk.Box(css_classes=["pl-punch"], halign=Gtk.Align.CENTER,
                        margin_top=max(7, height // 32)))
    clock = date = None
    if height >= 170:
        small = width < 150
        clock = Gtk.Label(css_classes=["pl-wall-time-sm" if small else "pl-wall-time"],
                          margin_top=max(10, height // 11))
        date = Gtk.Label(css_classes=["pl-wall-date"])
        wall.append(clock)
        wall.append(date)
    wall.append(Gtk.Box(vexpand=True))
    slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, halign=Gtk.Align.CENTER)
    wall.append(slot)
    caption_label = Gtk.Label(label=caption, css_classes=["pl-wall-date"], wrap=True,
                              justify=Gtk.Justification.CENTER, max_width_chars=18,
                              margin_start=8, margin_end=8)
    wall.append(caption_label)
    if height >= 240:
        dock = Gtk.Box(spacing=9, halign=Gtk.Align.CENTER, margin_top=12,
                       margin_bottom=max(12, height // 20))
        for _ in range(4):
            dock.append(Gtk.Box(css_classes=["pl-wall-app"]))
        wall.append(dock)
    else:
        wall.append(Gtk.Box(margin_bottom=max(8, height // 14)))
    shell.append(wall)

    if clock is not None:
        alive = {"on": True}

        def tick():
            if not alive["on"]:
                return GLib.SOURCE_REMOVE
            now = GLib.DateTime.new_now_local()
            clock.set_label(now.format("%H:%M"))
            date.set_label(now.format("%a, %d %b"))
            return GLib.SOURCE_CONTINUE

        tick()
        GLib.timeout_add_seconds(20, tick)
        # The timer ends itself on its next run once the phone is gone.
        shell.connect("destroy", lambda *_a: alive.update(on=False))

    def set_online(online):
        if online:
            wall.remove_css_class("pl-wall-off")
        else:
            wall.add_css_class("pl-wall-off")

    shell.wall, shell.clock, shell.date = wall, clock, date
    shell.slot, shell.caption, shell.set_online = slot, caption_label, set_online
    return shell


def stat_cell(label_text, value_text):
    """A small rounded metric cell (label above value); ``.value`` updates it."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True,
                  css_classes=["pl-stat-cell"])
    box.append(label(label_text, "pl-stat-label"))
    value = label(value_text, "pl-stat-value")
    value.set_ellipsize(3)
    box.append(value)
    box.value = value
    return box


def card(*children, spacing=10, padding=True, vexpand=False, hexpand=False):
    """A surface card; pass widgets in order."""
    box = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL,
        spacing=spacing,
        css_classes=["pl-card", "pl-card-pad"] if padding else ["pl-card"],
        vexpand=vexpand,
        hexpand=hexpand,
    )
    for child in children:
        if child is not None:
            box.append(child)
    return box


def panel(*children, spacing=0, vexpand=False, hexpand=False, width=None):
    box = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL,
        spacing=spacing,
        css_classes=["pl-panel"],
        vexpand=vexpand,
        hexpand=hexpand,
    )
    if width:
        box.set_size_request(width, -1)
    for child in children:
        if child is not None:
            box.append(child)
    return box


def panel_header(title, suffix=None):
    box = Gtk.Box(spacing=8, css_classes=["pl-panel-head"])
    box.append(label(title, "pl-section-title"))
    box.append(Gtk.Box(hexpand=True))
    if suffix is not None:
        box.append(suffix)
    return box


def pill(text, tone="good"):
    return Gtk.Label(label=text, css_classes=["pl-pill", f"pl-pill-{tone}"],
                     valign=Gtk.Align.CENTER)


def set_pill(widget, text, tone):
    """Update a pill in place (text and tone)."""
    widget.set_label(text)
    for candidate in ("good", "warn", "off", "accent"):
        widget.remove_css_class(f"pl-pill-{candidate}")
    widget.add_css_class(f"pl-pill-{tone}")


def dot(tone="good"):
    return Gtk.Box(css_classes=["pl-dot", f"pl-dot-{tone}"], valign=Gtk.Align.CENTER)


def stat(label_text, value_text):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    box.append(label(label_text.upper(), "pl-stat-label"))
    value = label(value_text, "pl-stat-value")
    box.append(value)
    box.value = value
    return box


def meter(fraction):
    """A thin progress meter; fraction is clamped to 0..1."""
    trough = Gtk.Box(css_classes=["pl-meter"])
    fill = Gtk.Box(css_classes=["pl-meter-fill"], hexpand=False)
    fill.set_size_request(int(max(0.0, min(1.0, fraction)) * 220), 6)
    trough.append(fill)
    return trough


def page_header(title, subtitle=None, suffix=None):
    box = Gtk.Box(spacing=16)
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True)
    text.append(label(title, "pl-page-title"))
    if subtitle:
        text.append(label(subtitle, "pl-page-sub", wrap=True))
    box.append(text)
    if suffix is not None:
        box.append(suffix)
    return box


def alert(text, tone="warn"):
    klass = {"warn": "pl-alert", "error": "pl-alert pl-alert-error",
             "info": "pl-alert pl-alert-info"}[tone]
    box = Gtk.Box(spacing=10, css_classes=klass.split())
    icon = {"warn": "dialog-warning-symbolic", "error": "dialog-error-symbolic",
            "info": "dialog-information-symbolic"}[tone]
    box.append(Gtk.Image(icon_name=icon, pixel_size=17, valign=Gtk.Align.START))
    box.append(label(text, None, wrap=True))
    return box


def empty_state(icon_name, title, body, action=None):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, css_classes=["pl-empty"])
    box.set_halign(Gtk.Align.CENTER)
    box.append(Gtk.Image(icon_name=icon_name, pixel_size=34, opacity=0.55))
    box.append(Gtk.Label(label=title, css_classes=["pl-empty-title"]))
    hint = Gtk.Label(label=body, wrap=True, justify=Gtk.Justification.CENTER,
                     max_width_chars=46, css_classes=["pl-dim"])
    box.append(hint)
    if action is not None:
        action.set_halign(Gtk.Align.CENTER)
        action.set_margin_top(4)
        box.append(action)
    return box


def kv(key, value, dim=False):
    row = Gtk.Box(spacing=12, css_classes=["pl-row"])
    row.append(label(key, "pl-dim"))
    row.append(Gtk.Box(hexpand=True))
    row.append(label(value, "pl-dim" if dim else None))
    return row


def separator():
    return Gtk.Box(css_classes=["pl-sep"])


def scroll(child, vexpand=True):
    window = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=vexpand)
    window.set_child(child)
    return window


def clamp(child, size=980):
    return Adw.Clamp(maximum_size=size, tightening_threshold=size - 80, child=child)


def button(text=None, icon_name=None, css=None, tooltip=None, on_click=None):
    """A button; with both text and an icon it shows both (Adw.ButtonContent).

    Gtk.Button keeps only the last of ``label``/``icon_name`` it is given, which
    silently turned every "icon + text" button into a bare icon.
    """
    kwargs = {"valign": Gtk.Align.CENTER}
    if text is not None and icon_name is not None:
        kwargs["child"] = Adw.ButtonContent(label=text, icon_name=icon_name,
                                            use_underline=False)
    elif text is not None:
        kwargs["label"] = text
    elif icon_name is not None:
        kwargs["icon_name"] = icon_name
    if tooltip:
        kwargs["tooltip_text"] = tooltip
    if css:
        kwargs["css_classes"] = css.split()
    widget = Gtk.Button(**kwargs)
    if on_click is not None:
        widget.connect("clicked", on_click)
    return widget
