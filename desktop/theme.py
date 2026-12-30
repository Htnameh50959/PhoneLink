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

# Design tokens: iOS. Light is iOS "grouped" (a flat #F2F2F7 canvas with white
# cards), dark is iOS dark mode (pure black canvas, #1C1C1E cards, #2C2C2E raised
# controls, hairline separators, no shadows). Both use Apple's system colours:
# blue for actions, green for switches and "on", orange and red for warnings.
# The layout keeps PhoneLink's device-centred home and slim icon rail. No Apple
# artwork, logo or name is used.
#
# ``accent`` fills things (buttons, the rail selection); ``accent_ink`` is the
# accent as text or an icon. On iOS they are the same system blue.
LIGHT = {
    "bg": "#F2F2F7",
    "grad_a": "#F2F2F7",
    "grad_b": "#F2F2F7",
    "grad_c": "#F2F2F7",
    "surface": "#FFFFFF",
    "surface_alt": "#F2F2F7",
    "surface_sunken": "#E9E9EE",
    "surface_hover": "#FFFFFF",
    "surface_glass": "rgba(255, 255, 255, 0.82)",
    "surface_tint": "#E5E5EA",
    "edge": "rgba(0, 0, 0, 0)",
    "text": "#000000",
    "text_dim": "#8A8A8E",
    "border": "#C6C6C8",
    "accent": "#007AFF",
    "accent_hi": "#007AFF",
    "accent_hover": "#0066D6",
    "accent_ink": "#007AFF",
    "accent_soft": "rgba(0, 122, 255, 0.12)",
    "accent_text": "#FFFFFF",
    "accent_glow": "rgba(0, 0, 0, 0)",
    "success": "#34C759",
    "success_soft": "rgba(52, 199, 89, 0.15)",
    "warning": "#FF9500",
    "warning_soft": "rgba(255, 149, 0, 0.14)",
    "error": "#FF3B30",
    "error_soft": "rgba(255, 59, 48, 0.12)",
    "shadow": "rgba(0, 0, 0, 0)",
    "shadow_strong": "rgba(0, 0, 0, 0.16)",
    "hero_start": "#FFFFFF",
    "hero_end": "#FFFFFF",
    "phone_shell": "#1C1C1E",
    "wall_a": "#5AC8FA",
    "wall_b": "#007AFF",
    "wall_c": "#5856D6",
    "scrim": "#000000",
}

# iOS dark mode: pure black canvas, #1C1C1E grouped cards on top, #2C2C2E for
# raised controls, hairline separators, no shadows, and Apple's dark system
# colours (blue #0A84FF, green #30D158, orange #FF9F0A, red #FF453A).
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
    "surface_tint": "#2C2C2E",
    "edge": "rgba(0, 0, 0, 0)",
    "text": "#FFFFFF",
    "text_dim": "#98989F",
    "border": "#38383A",
    "accent": "#0A84FF",
    "accent_hi": "#0A84FF",
    "accent_hover": "#409CFF",
    "accent_ink": "#0A84FF",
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
    "wall_a": "#64D2FF",
    "wall_b": "#0A84FF",
    "wall_c": "#5E5CE6",
    "scrim": "#000000",
}

# Feature colours: iOS system colours, one per module, on rounded-square icons
# (like the iOS Settings list).
HUES = {
    "blue": ("#007AFF", "#007AFF"),
    "indigo": ("#5856D6", "#5856D6"),
    "purple": ("#AF52DE", "#AF52DE"),
    "pink": ("#FF2D55", "#FF2D55"),
    "red": ("#FF3B30", "#FF3B30"),
    "orange": ("#FF9500", "#FF9500"),
    "amber": ("#FFCC00", "#FFCC00"),
    "green": ("#34C759", "#34C759"),
    "teal": ("#30B0C7", "#30B0C7"),
    "cyan": ("#32ADE6", "#32ADE6"),
}

_HUE_CSS = "".join(
    ".pl-hue-%s {{ background-image: linear-gradient(145deg, %s 0%%, %s 100%%); }}\n"
    % (name, a, b) for name, (a, b) in HUES.items())

# Every page shares one frame: the same gap to the rail and to the window edge.
PAGE_MARGIN = {"top": 6, "bottom": 28, "start": 14, "end": 30}

_CSS = """
/* Native controls (switches, checks, focus rings, links) and libadwaita's own
   surfaces (popovers, dialogs, menus) use the iOS palette, so stock
   widgets match the pages in both schemes. */
@define-color accent_bg_color {accent};
@define-color accent_color {accent_ink};
@define-color accent_fg_color #FFFFFF;
@define-color window_bg_color {bg};
@define-color window_fg_color {text};
@define-color view_bg_color {surface};
@define-color view_fg_color {text};
@define-color card_bg_color {surface};
@define-color card_fg_color {text};
@define-color headerbar_bg_color {bg};
@define-color headerbar_fg_color {text};
@define-color popover_bg_color {surface};
@define-color popover_fg_color {text};
@define-color dialog_bg_color {surface};
@define-color dialog_fg_color {text};
@define-color success_color {success};
@define-color warning_color {warning};
@define-color error_color {error};
@define-color destructive_color {error};

/* ------------------------------------------------------------------ canvas */
window.pl-root {{
    background-color: {bg};
    background-image: linear-gradient(155deg, {grad_a} 0%, {grad_b} 46%, {grad_c} 100%);
    color: {text};
}}
headerbar.pl-headerbar {{
    background: transparent;
    box-shadow: none;
    border: none;
    min-height: 56px;
}}
window.pl-root headerbar {{
    background: transparent;
    box-shadow: none;
}}
.pl-content, .pl-content > scrolledwindow, .pl-content viewport,
.pl-content scrolledwindow > viewport {{
    background: transparent;
}}
.pl-brand-name {{
    font-size: 16px;
    font-weight: 700;
    letter-spacing: -0.3px;
}}
.pl-brand-sub {{
    font-size: 11px;
    color: {text_dim};
}}
.pl-header-chip {{
    background-color: {surface_glass};
    border-radius: 999px;
    padding: 3px 6px 3px 6px;
    box-shadow: 0 2px 10px {shadow}, inset 0 0 0 1px {edge};
}}
.pl-header-chip dropdown > button, .pl-header-chip combobox > box > button,
.pl-header-chip button.combo {{
    background: transparent;
    box-shadow: none;
    border: none;
    font-weight: 700;
}}
.pl-header-chip .pl-pill {{
    margin-left: 2px;
}}

/* -------------------------------------------------------------- icon rail */
/* A floating translucent rail, like the iPadOS sidebar: the active item is a
   filled system-blue rounded rectangle. */
.pl-sidebar {{
    background: transparent;
}}
.pl-rail {{
    background-color: {surface_glass};
    border-radius: 28px;
    margin: 2px 0 16px 12px;
    padding: 10px 6px 12px 6px;
    box-shadow: 0 4px 18px {shadow}, inset 0 0 0 1px {edge};
}}
.pl-nav-scroll, .pl-nav-scroll > viewport {{
    background: transparent;
}}
.pl-rail-item {{
    background: transparent;
    border: none;
    box-shadow: none;
    border-radius: 18px;
    padding: 5px 2px 7px 2px;
    margin: 2px 0;
    color: {text_dim};
    transition: background-color 140ms ease, color 140ms ease;
}}
.pl-rail-item:hover {{
    background: transparent;
    color: {text};
}}
.pl-rail-icon {{
    border-radius: 11px;
    min-width: 52px;
    min-height: 32px;
    transition: background-color 140ms ease, box-shadow 140ms ease;
}}
.pl-rail-item:hover .pl-rail-icon {{
    background-color: {surface_sunken};
}}
.pl-rail-item:checked {{
    color: {accent_ink};
    background: transparent;
}}
.pl-rail-item:checked .pl-rail-icon {{
    background-color: {accent};
    background-image: linear-gradient(135deg, {accent_hi} 0%, {accent} 100%);
    color: {accent_text};
    box-shadow: 0 6px 14px {accent_glow};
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
    font-size: 32px;
    font-weight: 700;
    letter-spacing: 0.2px;
    color: {text};
}}
.pl-page-sub {{
    font-size: 14px;
    color: {text_dim};
}}
.pl-section-title {{
    font-size: 19px;
    font-weight: 700;
    letter-spacing: 0.1px;
    color: {text};
}}
.pl-dim {{
    color: {text_dim};
}}
.pl-skeleton {{
    background-color: {surface_sunken};
    border-radius: 999px;
    min-height: 13px;
}}
.pl-mono {{
    font-family: monospace;
    font-size: 11px;
}}

/* ------------------------------------------------------------------- cards */
.pl-card {{
    background-color: {surface};
    border-radius: 18px;
    box-shadow: 0 2px 14px {shadow}, inset 0 0 0 1px {edge};
}}
.pl-card-pad {{
    padding: 22px;
}}
.pl-card-flat {{
    background-color: {surface};
    border: 1px solid {border};
    border-radius: 18px;
}}
.pl-hero {{
    border-radius: 28px;
    background-color: {surface};
    background-image: linear-gradient(135deg, {hero_start} 0%, {hero_end} 100%);
    box-shadow: 0 2px 14px {shadow}, inset 0 0 0 1px {edge};
}}
.pl-stage {{
    background-color: {surface};
    background-image: linear-gradient(180deg, {hero_start} 0%, {surface} 56%);
    border-radius: 22px;
    box-shadow: 0 6px 24px {shadow}, inset 0 0 0 1px {edge};
    padding: 28px 22px 22px 22px;
}}
.pl-device-shell {{
    background-color: {phone_shell};
    border-radius: 36px;
    padding: 6px;
    box-shadow: 0 20px 40px {shadow_strong}, inset 0 0 0 1px rgba(255, 255, 255, 0.06);
}}
.pl-device-screen {{
    background-image: linear-gradient(160deg, {hero_start} 0%, {hero_end} 100%);
    border-radius: 30px;
}}
.pl-wall {{
    background-image: linear-gradient(162deg, {wall_a} 0%, {wall_b} 58%, {wall_c} 100%);
    border-radius: 30px;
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
    font-size: 40px;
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
    opacity: 0.92;
}}
.pl-wall-app {{
    background-color: rgba(255, 255, 255, 0.30);
    border-radius: 8px;
    min-width: 26px;
    min-height: 26px;
}}
.pl-device-name {{
    font-size: 23px;
    font-weight: 700;
    letter-spacing: -0.4px;
}}
.pl-quick {{
    background-color: {surface};
    border: none;
    border-radius: 20px;
    padding: 14px;
    box-shadow: 0 2px 12px {shadow}, inset 0 0 0 1px {edge};
    transition: box-shadow 160ms ease, background-color 160ms ease;
}}
.pl-quick:hover {{
    background-color: mix({surface}, {text}, 0.04);
    box-shadow: none;
}}
.pl-ftile {{
    background-color: {surface};
    border: none;
    border-radius: 20px;
    padding: 18px 16px 16px 16px;
    box-shadow: 0 2px 12px {shadow}, inset 0 0 0 1px {edge};
    transition: box-shadow 160ms ease, background-color 160ms ease;
}}
.pl-ftile:hover {{
    background-color: mix({surface}, {text}, 0.04);
    box-shadow: none;
}}
.pl-ftile:active {{
    background-color: mix({surface}, {text}, 0.09);
}}
.pl-page button.pl-action, .pl-page menubutton.pl-action > button.toggle,
button.pl-action, menubutton.pl-action > button {{
    background-color: {surface_alt};
    background-image: none;
    border: none;
    border-radius: 20px;
    padding: 14px 6px 12px 6px;
    min-width: 82px;
    box-shadow: none;
    transition: background-color 140ms ease, box-shadow 140ms ease;
}}
.pl-page button.pl-action:hover, .pl-page menubutton.pl-action > button.toggle:hover,
.pl-page menubutton.pl-action > button.toggle:checked {{
    background-color: {surface_tint};
    box-shadow: inset 0 0 0 1.5px alpha({accent}, 0.30);
}}
.pl-page button.pl-action:disabled, .pl-page menubutton.pl-action > button.toggle:disabled {{
    opacity: 0.45;
}}
.pl-action-label {{
    font-size: 12.5px;
    font-weight: 700;
    color: {text};
}}
.pl-media-pill {{
    background-color: {surface_alt};
    border-radius: 999px;
    padding: 3px;
}}
.pl-ftile-title {{
    font-size: 15px;
    font-weight: 700;
    letter-spacing: -0.1px;
    color: {text};
}}
.pl-ftile-sub {{
    font-size: 12px;
    color: {text_dim};
}}
.pl-hue {{
    border-radius: 10px;
    color: #FFFFFF;
}}
.pl-r7 {{ border-radius: 7px; }}
.pl-r8 {{ border-radius: 8px; }}
.pl-r10 {{ border-radius: 10px; }}
.pl-r12 {{ border-radius: 12px; }}
.pl-r14 {{ border-radius: 14px; }}
.pl-r16 {{ border-radius: 16px; }}
.pl-r20 {{ border-radius: 20px; }}
.pl-r24 {{ border-radius: 24px; }}
.pl-hue image {{
    color: #FFFFFF;
}}
.pl-tile {{
    border-radius: 9px;
    min-width: 38px;
    min-height: 38px;
}}
.pl-tile-accent {{ background-color: {accent_soft}; color: {accent_ink}; }}
.pl-tile-good {{ background-color: {success_soft}; color: {success}; }}
.pl-tile-warn {{ background-color: {warning_soft}; color: {warning}; }}
.pl-tile-error {{ background-color: {error_soft}; color: {error}; }}
/* List icons: a solid rounded square with a white glyph (iOS Settings). */
.pl-tile.pl-tile-solid {{
    color: #FFFFFF;
}}
.pl-tile.pl-tile-solid image {{
    color: #FFFFFF;
}}

/* -------------------------------------------------------------- indicators */
.pl-pill {{
    border-radius: 999px;
    padding: 4px 11px;
    font-size: 11.5px;
    font-weight: 700;
}}
.pl-pill-good {{ background-color: {success_soft}; color: {success}; }}
.pl-pill-warn {{ background-color: {warning_soft}; color: {warning}; }}
.pl-pill-off {{ background-color: {surface_sunken}; color: {text_dim}; }}
.pl-pill-accent {{ background-color: {accent_soft}; color: {accent_ink}; }}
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
    font-weight: 700;
    color: {text_dim};
}}
.pl-stat-value {{
    font-size: 16px;
    font-weight: 700;
    color: {text};
}}
.pl-stat-cell {{
    background-color: {surface_alt};
    border-radius: 18px;
    padding: 11px 13px;
}}
.pl-meter {{
    border-radius: 999px;
    min-height: 6px;
    background-color: {surface_sunken};
}}
.pl-meter-fill {{
    border-radius: 999px;
    background-color: {accent};
    background-image: linear-gradient(90deg, {accent_hi} 0%, {accent} 100%);
}}

/* ------------------------------------------------------------- containers */
.pl-toolbar {{
    background-color: {surface};
    border-radius: 999px;
    padding: 6px 8px;
    box-shadow: 0 2px 12px {shadow}, inset 0 0 0 1px {edge};
}}
.pl-panel {{
    background-color: {surface};
    border-radius: 18px;
    box-shadow: 0 2px 14px {shadow}, inset 0 0 0 1px {edge};
}}
.pl-panel-head {{
    padding: 20px 22px 10px 22px;
}}
.pl-row {{
    padding: 10px 14px;
    border-radius: 16px;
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
.pl-bubble {{
    padding: 8px 14px;
    border-radius: 18px;
}}
.pl-bubble-theirs {{
    background-color: {surface_alt};
}}
.pl-bubble-mine {{
    background-color: {accent};
    color: #ffffff;
}}
.pl-bubble-time {{
    font-size: 11px;
    opacity: 0.7;
}}
.pl-strong {{
    font-weight: 700;
}}
.pl-sep {{
    background-color: {border};
    min-height: 1px;
}}
.pl-empty {{
    padding: 34px 20px;
}}
.pl-empty-halo {{
    background: transparent;
    color: {text_dim};
}}
.pl-empty-halo image {{
    color: {text_dim};
}}
.pl-empty-title {{
    font-size: 20px;
    font-weight: 700;
    letter-spacing: -0.2px;
    color: {text};
}}
.pl-thumb {{
    border-radius: 16px;
    background-color: {surface_sunken};
}}
.pl-alert {{
    border-radius: 18px;
    padding: 13px 16px;
    background-color: {warning_soft};
    color: {warning};
}}
.pl-alert-error {{
    background-color: {error_soft};
    color: {error};
}}
.pl-alert-info {{
    background-color: {accent_soft};
    color: {accent_ink};
}}
.pl-code {{
    font-family: monospace;
    font-size: 10.5px;
    background-color: {surface_sunken};
    border-radius: 14px;
    padding: 10px;
    color: {text_dim};
}}
.pl-hero-metric {{
    font-size: 24px;
    font-weight: 700;
    letter-spacing: -0.4px;
    color: {text};
}}

/* ---------------------------------------------------------------- buttons */
/* Primary actions are filled capsules in system blue (iOS "filled" buttons). */
button.suggested-action {{
    background-color: {accent};
    background-image: linear-gradient(135deg, {accent_hi} 0%, {accent} 100%);
    color: {accent_text};
    border-radius: 999px;
    padding: 8px 20px;
    min-height: 22px;
    font-weight: 700;
    box-shadow: 0 6px 14px {accent_glow};
}}
button.suggested-action:hover {{
    background-color: {accent_hover};
    background-image: none;
    box-shadow: 0 8px 18px {accent_glow};
}}
button.suggested-action:disabled {{
    background-color: {surface_sunken};
    background-image: none;
    color: {text_dim};
    box-shadow: none;
}}
button.suggested-action.circular, button.suggested-action.image-button {{
    padding: 8px;
}}
button.pl-soft {{
    background-color: {accent_soft};
    background-image: none;
    color: {accent_ink};
    border-radius: 999px;
    padding: 8px 18px;
    font-weight: 700;
    box-shadow: none;
}}
button.pl-soft:hover {{
    background-color: alpha({accent}, 0.20);
}}
button.pl-soft:checked {{
    background-color: {accent};
    color: {accent_text};
}}
button.pl-soft:disabled {{
    background-color: {surface_sunken};
    color: {text_dim};
}}
button.destructive-action {{
    background-color: {error_soft};
    background-image: none;
    color: {error};
    border-radius: 999px;
    font-weight: 700;
    box-shadow: none;
}}
button.destructive-action:hover {{
    background-color: {error};
    color: #FFFFFF;
}}
/* Plain (non-flat) buttons: iOS "gray" capsules with blue text. */
.pl-page button:not(.flat):not(.suggested-action):not(.destructive-action):not(.pl-soft):not(.pl-quick):not(.pl-ftile):not(.pl-rail-item):not(.image-button):not(.toggle):not(.pl-key):not(.pl-round):not(.pl-action) {{
    background-color: {surface_sunken};
    color: {accent_ink};
    border-radius: 999px;
    padding-left: 16px;
    padding-right: 16px;
    font-weight: 700;
}}
.pl-page button:not(.flat):not(.suggested-action):not(.destructive-action):not(.pl-soft):not(.pl-quick):not(.pl-ftile):not(.pl-rail-item):not(.image-button):not(.toggle):not(.pl-key):not(.pl-round):not(.pl-action):hover {{
    background-color: {accent_soft};
    color: {accent_ink};
}}
/* Grouped and spin buttons keep their shared edges. */
.pl-page .linked > button, .pl-page .linked > button:hover {{
    border-radius: 0;
    padding-left: 10px;
    padding-right: 10px;
}}
.pl-page .linked > button:first-child {{
    border-top-left-radius: 999px;
    border-bottom-left-radius: 999px;
}}
.pl-page .linked > button:last-child {{
    border-top-right-radius: 999px;
    border-bottom-right-radius: 999px;
}}
.pl-page spinbutton > button, .pl-page spinbutton > button:hover {{
    border-radius: 0;
    padding-left: 8px;
    padding-right: 8px;
    background-color: transparent;
}}
/* Flat buttons are iOS "plain" buttons: system-blue text and glyphs. */
.pl-page button.flat {{
    border-radius: 999px;
    font-weight: 600;
    color: {accent_ink};
}}
.pl-page button.flat:disabled {{
    color: alpha({text_dim}, 0.6);
}}
.pl-page button.flat:hover {{
    background-color: {accent_soft};
    color: {accent_ink};
}}
.pl-page button.image-button {{
    border-radius: 999px;
}}
.pl-page button.image-button:not(.flat):not(.suggested-action):not(.destructive-action):not(.pl-soft) {{
    background-color: {surface_sunken};
    color: {accent_ink};
}}
.pl-page togglebutton, .pl-page button.toggle {{
    border-radius: 999px;
}}
.pl-page button.toggle:checked {{
    background-color: {accent_soft};
    color: {accent_ink};
}}
.pl-page dropdown > button, .pl-page combobox > box > button {{
    border-radius: 999px;
    padding-left: 14px;
    padding-right: 10px;
    background-color: {surface_sunken};
    font-weight: 700;
}}
.pl-page dropdown > button:hover, .pl-page combobox > box > button:hover {{
    background-color: {accent_soft};
}}
.pl-page entry, .pl-page searchentry, .pl-page spinbutton, .pl-page textview {{
    border-radius: 10px;
}}
.pl-page entry, .pl-page searchentry, .pl-page spinbutton {{
    background-color: {surface_sunken};
    min-height: 38px;
    box-shadow: none;
}}
.pl-page entry:focus-within, .pl-page searchentry:focus-within {{
    background-color: {surface};
    box-shadow: inset 0 0 0 2px alpha({accent}, 0.60);
}}
.pl-crumb {{
    color: {text_dim};
    font-size: 12px;
    font-family: monospace;
}}
.pl-overline {{
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.8px;
    color: {text_dim};
}}
toast {{
    border-radius: 999px;
}}
/* libadwaita preference lists become soft cards, like every other surface. */
.pl-page list.boxed-list, .pl-page list.content {{
    background-color: {surface};
    border: none;
    border-radius: 14px;
    box-shadow: 0 2px 14px {shadow}, inset 0 0 0 1px {edge};
}}
.pl-page list.boxed-list > row, .pl-page list.content > row {{
    border-color: {border};
    min-height: 58px;
}}
.pl-page list.boxed-list > row:first-child {{
    border-top-left-radius: 14px;
    border-top-right-radius: 14px;
}}
.pl-page list.boxed-list > row:last-child {{
    border-bottom-left-radius: 14px;
    border-bottom-right-radius: 14px;
}}
.pl-page list.boxed-list > row:hover {{
    background-color: {surface_alt};
}}
.pl-page row .title {{
    font-weight: 600;
}}
.pl-page preferencesgroup > box > box.header {{
    margin-bottom: 4px;
}}
/* iOS grouped-list section headers: small, grey, upper case. */
.pl-page preferencesgroup > box > box.header label.heading,
.pl-page preferencesgroup > box > box.header label.title {{
    font-size: 13px;
    font-weight: 500;
    letter-spacing: 0.4px;
    text-transform: uppercase;
    color: {text_dim};
    margin-left: 14px;
}}
.pl-page preferencesgroup > box > box.header label.dim-label {{
    margin-left: 14px;
}}
/* iOS switches are green when on. */
switch:checked {{
    background-color: {success};
}}
switch:checked > slider {{
    background-color: #FFFFFF;
}}
/* Inside a panel the list is already on a card: no second shadow. */
.pl-panel list.boxed-list {{
    box-shadow: none;
    background-color: {surface_alt};
    border-radius: 18px;
}}
.pl-panel list.boxed-list > row:first-child {{
    border-top-left-radius: 18px;
    border-top-right-radius: 18px;
}}
.pl-panel list.boxed-list > row:last-child {{
    border-bottom-left-radius: 18px;
    border-bottom-right-radius: 18px;
}}
popover > contents {{
    border-radius: 18px;
}}
/* A QR code must stay dark-on-white to scan, in either scheme. */
.pl-qr {{
    background-color: #FFFFFF;
    padding: 12px;
}}

/* ------------------------------------------------- picture windows (mirror) */
/* The phone picture sits on a dark stage in both schemes, like a viewer. */
.pl-picture-stage {{
    background-color: {scrim};
    color: #FFFFFF;
}}
.pl-picture-stage label.pl-picture-status {{
    color: rgba(255, 255, 255, 0.86);
    font-size: 17px;
    font-weight: 700;
}}
.pl-navbar {{
    background-color: {surface_glass};
    border-radius: 999px;
    padding: 4px 10px;
    margin: 8px 0 10px 0;
    box-shadow: 0 2px 10px {shadow}, inset 0 0 0 1px {edge};
}}
.pl-navbar button {{
    border-radius: 999px;
    min-width: 44px;
}}
window.pl-root headerbar.pl-toolbar-header button {{
    border-radius: 999px;
    min-width: 30px;
    padding-left: 6px;
    padding-right: 6px;
}}
window.pl-root headerbar.pl-toolbar-header button:checked {{
    background-color: {accent_soft};
    color: {accent_ink};
}}
window.pl-root headerbar.pl-toolbar-header button.pl-recording:checked {{
    background-color: {error_soft};
    color: {error};
}}

""" + _HUE_CSS


def css_for(tokens):
    """The stylesheet for one palette."""
    return _CSS.format(**tokens)


def tokens_for(dark):
    """The palette for one scheme."""
    return dict(DARK if dark else LIGHT)


def install(display=None, style_manager=None):
    """Apply the palette for the current colour scheme and keep it in sync."""
    display = display or Gdk.Display.get_default()
    if display is None:
        return None
    style_manager = style_manager or Adw.StyleManager.get_default()
    provider = Gtk.CssProvider()

    def apply(*_args):
        tokens = tokens_for(style_manager.get_dark())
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


_RADII = (7, 8, 10, 12, 14, 16, 20, 24)


def corner_class(size):
    """The iOS-style corner for an icon ``size`` px wide (about 22 % of it)."""
    want = size * 0.225
    return "pl-r%d" % min(_RADII, key=lambda r: abs(r - want))


def icon_tile(icon_name, tone="accent", pixel=20, size=38):
    box = Gtk.Box(
        css_classes=["pl-tile", f"pl-tile-{tone}", "pl-tile-solid",
                     f"pl-hue-{tile_hue(icon_name, tone)}", corner_class(size)],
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
    """A rounded-square icon in one of the feature colours (HUES), as on iOS."""
    # hexpand/vexpand explicitly off: the centred image would otherwise make
    # the round icon (and the row holding it) stretch across the window.
    box = Gtk.Box(css_classes=["pl-hue", f"pl-hue-{hue if hue in HUES else 'blue'}",
                               corner_class(size)],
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
    body.append(hue_icon(icon_name, hue, 50, 24))
    name = Gtk.Label(label=title, xalign=0, ellipsize=3, margin_top=12,
                     css_classes=["pl-ftile-title"])
    body.append(name)
    body.append(Gtk.Label(label=subtitle, xalign=0, ellipsize=3,
                          css_classes=["pl-ftile-sub"]))
    tile.set_child(body)
    tile.set_size_request(width, -1)
    if on_click is not None:
        tile.connect("clicked", on_click)
    return tile


def action_content(title, icon_name, hue):
    """The inside of an action tile: a round colour icon over a short name."""
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, halign=Gtk.Align.CENTER,
                   valign=Gtk.Align.CENTER)
    icon = hue_icon(icon_name, hue, 42, 20)
    icon.set_halign(Gtk.Align.CENTER)
    body.append(icon)
    body.append(Gtk.Label(label=title, css_classes=["pl-action-label"], ellipsize=3,
                          justify=Gtk.Justification.CENTER))
    return body


def action_tile(title, icon_name, hue, tooltip=None, on_click=None):
    """A compact square action (device window): round colour icon and a name."""
    tile = Gtk.Button(css_classes=["pl-action"], tooltip_text=tooltip or title,
                      child=action_content(title, icon_name, hue))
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


def page_header(title, subtitle=None, suffix=None, icon_name=None, hue="blue"):
    """A page's title block: optional round feature icon, big title, one line.

    ``.set_icon(icon_name, hue)`` adds or replaces the icon later (the suite
    sets it from the feature list once a page is built).
    """
    box = Gtk.Box(spacing=16, margin_bottom=4)
    slot = Gtk.Box(valign=Gtk.Align.CENTER, visible=False)
    box.append(slot)
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True,
                   valign=Gtk.Align.CENTER)
    text.append(label(title, "pl-page-title"))
    if subtitle:
        text.append(label(subtitle, "pl-page-sub", wrap=True))
    box.append(text)
    if suffix is not None:
        suffix.set_valign(Gtk.Align.CENTER)
        box.append(suffix)

    def set_icon(name, colour="blue"):
        while (child := slot.get_first_child()) is not None:
            slot.remove(child)
        if name:
            slot.append(hue_icon(name, colour, 54, 26))
        slot.set_visible(bool(name))

    box.set_icon = set_icon
    if icon_name:
        set_icon(icon_name, hue)
    return box


def page_margins(widget):
    """Give a page the shared frame (PAGE_MARGIN) and return it."""
    widget.set_margin_top(PAGE_MARGIN["top"])
    widget.set_margin_bottom(PAGE_MARGIN["bottom"])
    widget.set_margin_start(PAGE_MARGIN["start"])
    widget.set_margin_end(PAGE_MARGIN["end"])
    return widget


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
    """Nothing to show yet: a large grey symbol, a title, one hint, an action (iOS)."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, css_classes=["pl-empty"])
    box.set_halign(Gtk.Align.CENTER)
    halo = Gtk.Box(css_classes=["pl-empty-halo"], width_request=84, height_request=84,
                   halign=Gtk.Align.CENTER, hexpand=False, vexpand=False, margin_bottom=6)
    halo.append(Gtk.Image(icon_name=icon_name, pixel_size=52, hexpand=True, vexpand=True,
                          halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER))
    box.append(halo)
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


def fit_screen(width, height):
    """A window size that leaves room for a top bar and a dock on the smallest screen here.
    Wayland tells a program the size of the screen, not how much of it is free."""
    display = Gdk.Display.get_default()
    monitors = display.get_monitors() if display else []
    for monitor in monitors:
        screen = monitor.get_geometry()
        width, height = min(width, screen.width - 40), min(height, screen.height - 170)
    return max(width, 320), max(height, 480)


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
