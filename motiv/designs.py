"""GUI designs: 6 distinct GPU-sculpted 3D trailer card frames and palettes."""

from __future__ import annotations

import copy
import re

from .qt import QtGui

QColor = QtGui.QColor

# ============================================================================
# Legacy palettes (available in menu)
# ============================================================================

LEGACY_THEMES = {
    "midnight": {"name": "Midnight", "background": "#0f0f23", "accent": "#e94560", "text": "#ffffff", "text_secondary": "#888888"},
    "carbon": {"name": "Carbon", "background": "#121212", "accent": "#bb86fc", "text": "#e1e1e1", "text_secondary": "#808080"},
    "ocean": {"name": "Ocean Deep", "background": "#0a1628", "accent": "#64ffda", "text": "#ccd6f6", "text_secondary": "#8892b0"},
    "forest": {"name": "Forest Night", "background": "#0d1f0d", "accent": "#98c379", "text": "#d4e4d4", "text_secondary": "#7a9f7a"},
    "ember": {"name": "Ember Glow", "background": "#1a0a0a", "accent": "#ff6b35", "text": "#f5e6e0", "text_secondary": "#a08080"},
    "nord": {"name": "Nord", "background": "#2e3440", "accent": "#88c0d0", "text": "#eceff4", "text_secondary": "#d8dee9"},
    "oled_pure": {"name": "OLED Pure Black", "background": "#000000", "accent": "#00ff88", "text": "#ffffff", "text_secondary": "#666666"},
    "oled_neon": {"name": "OLED Neon", "background": "#000000", "accent": "#00ffff", "text": "#ffffff", "text_secondary": "#888888"},
    "oled_crimson": {"name": "OLED Crimson", "background": "#000000", "accent": "#ff2244", "text": "#ffcccc", "text_secondary": "#663333"},
    "oled_minimal": {"name": "OLED Minimal", "background": "#000000", "accent": "#ffffff", "text": "#ffffff", "text_secondary": "#444444"},
    "oled_aurora": {"name": "OLED Aurora", "background": "#000000", "accent": "#00ff99", "text": "#ccffee", "text_secondary": "#336655"},
    "win11_acrylic_smoke": {"name": "Win11 Acrylic (Smoke)", "background": "#181a1e", "accent": "#60cdff", "text": "#ffffff",
                            "text_secondary": "rgba(255,255,255,0.70)", "acrylic": True, "acrylic_tint": "#0c0f14", "acrylic_opacity": 0.72},
    "win11_acrylic_slate": {"name": "Win11 Acrylic (Slate)", "background": "#12161c", "accent": "#8aa0ff", "text": "#ffffff",
                            "text_secondary": "rgba(255,255,255,0.68)", "acrylic": True, "acrylic_tint": "#101521", "acrylic_opacity": 0.70},
    "win11_acrylic_ice": {"name": "Win11 Acrylic (Ice)", "background": "#1e2228", "accent": "#a7f3ff", "text": "#ffffff",
                          "text_secondary": "rgba(255,255,255,0.72)", "acrylic": True, "acrylic_tint": "#0f1317", "acrylic_opacity": 0.62},
    "win11_acrylic_teal": {"name": "Win11 Acrylic (Teal)", "background": "#101818", "accent": "#5eead4", "text": "#ffffff",
                           "text_secondary": "rgba(255,255,255,0.68)", "acrylic": True, "acrylic_tint": "#081514", "acrylic_opacity": 0.70},
    "win11_acrylic_rose": {"name": "Win11 Acrylic (Rose)", "background": "#1a1014", "accent": "#fb7185", "text": "#ffffff",
                           "text_secondary": "rgba(255,255,255,0.68)", "acrylic": True, "acrylic_tint": "#1a0b10", "acrylic_opacity": 0.70},
}

# ============================================================================
# Designs
# ============================================================================
# There is NO outer Qt card box: each tile's border, corner geometry, bevel,
# glow, and shadow are sculpted directly in 3D inside the video shader so the
# frame hugs the trailer edge and rotates in true 3D perspective with the video.
# ``bg_center`` and ``bg_edge`` define the seamless window-space backdrop drawn
# identically by Qt's Backdrop and the shader's outer region.

DESIGNS: dict[str, dict] = {
    "obsidian": {
        "name": "Liquid Glass",
        "short": "Glass",
        "style_id": 0,
        "swatch": ("#6fa8ff", "#38bdf8"),
        "light_mode": False,
        "bg_center": "#111726",
        "bg_edge": "#06080e",
        "bg_grid": 0.0,
        "plate": "#0b0f18",
        "accent": "#76a9ff",
        "accent2": "#38bdf8",
        "text": "#f4f7ff",
        "text_dim": "#8d99b2",
        "topbar": ("#0a0d15", "#070910"),
        "topbar_line": "rgba(130,175,255,0.14)",
        "ui_font": "Segoe UI Variable Display",
        "chip_radius": 9,
        "title": {
            "font": "Segoe UI Semibold",
            "size": 15.5,
            "weight": 600,
            "spacing": 0.4,
            "upper": False,
            "color": "#f6f9ff",
            "accent_bar": False,
            "align": "center",
        },
        "shader": {
            "inset": 15, "radius": 18, "frame_w": 4.2, "fit": 1,
            "angle": 9.0, "lift": 0.028, "parallax": 0.048,
            "glare": 0.52, "foil": 0.0, "shadow": 0.72, "glow": 0.34,
            "vignette": 0.14, "scan": 0.0,
            "frame_a": "#8cb8ff", "frame_b": "#22d3ee", "glow_color": "#5b92ff",
        },
    },
    "cyber": {
        "name": "Cyber Visor",
        "short": "Visor",
        "style_id": 1,
        "swatch": ("#00e5ff", "#ff4d8d"),
        "light_mode": False,
        "bg_center": "#0f131b",
        "bg_edge": "#06070b",
        "bg_grid": 0.06,
        "plate": "#0a0d13",
        "accent": "#00e5ff",
        "accent2": "#ff4d8d",
        "text": "#ebfbff",
        "text_dim": "#7c94a3",
        "topbar": ("#0b0e14", "#080a0f"),
        "topbar_line": "rgba(0,229,255,0.18)",
        "ui_font": "Cascadia Mono",
        "chip_radius": 4,
        "title": {
            "font": "Cascadia Mono",
            "size": 13.5,
            "weight": 700,
            "spacing": 2.2,
            "upper": True,
            "color": "#e8fbff",
            "accent_bar": True,
            "align": "left",
        },
        "shader": {
            "inset": 15, "radius": 18, "frame_w": 5.0, "fit": 1,
            "angle": 8.5, "lift": 0.025, "parallax": 0.045,
            "glare": 0.42, "foil": 0.0, "shadow": 0.68, "glow": 0.42,
            "vignette": 0.14, "scan": 0.14,
            "frame_a": "#00e5ff", "frame_b": "#ff4d8d", "glow_color": "#00d8f5",
        },
    },
    "prism": {
        "name": "Prism Collector",
        "short": "Prism",
        "style_id": 2,
        "swatch": ("#c084fc", "#67e8f9"),
        "light_mode": False,
        "bg_center": "#151226",
        "bg_edge": "#07070e",
        "bg_grid": 0.0,
        "plate": "#0d0c18",
        "accent": "#c4b5fd",
        "accent2": "#67e8f9",
        "text": "#f7f5ff",
        "text_dim": "#9a96ba",
        "topbar": ("#0d0b18", "#090812"),
        "topbar_line": "rgba(196,181,253,0.18)",
        "ui_font": "Segoe UI Variable Display",
        "chip_radius": 10,
        "title": {
            "font": "Segoe UI Variable Display",
            "size": 15.5,
            "weight": 700,
            "spacing": 0.8,
            "upper": False,
            "color": "#ffffff",
            "accent_bar": False,
            "align": "center",
        },
        "shader": {
            "inset": 16, "radius": 16, "frame_w": 6.2, "fit": 1,
            "angle": 10.5, "lift": 0.032, "parallax": 0.054,
            "glare": 0.58, "foil": 0.46, "shadow": 0.78, "glow": 0.44,
            "vignette": 0.12, "scan": 0.0,
            "frame_a": "#d8b4fe", "frame_b": "#67e8f9", "glow_color": "#a78bfa",
        },
    },
    "cinema": {
        "name": "Gilded Cinema",
        "short": "Cinema",
        "style_id": 3,
        "swatch": ("#e2be78", "#7d5b28"),
        "light_mode": False,
        "bg_center": "#1d1712",
        "bg_edge": "#090706",
        "bg_grid": 0.0,
        "plate": "#120f0c",
        "accent": "#e2be78",
        "accent2": "#b58b43",
        "text": "#f7f0e4",
        "text_dim": "#9c8f7d",
        "topbar": ("#120e0b", "#0c0907"),
        "topbar_line": "rgba(226,190,120,0.18)",
        "ui_font": "Segoe UI Variable Display",
        "chip_radius": 5,
        "title": {
            "font": "Georgia",
            "size": 16.0,
            "weight": 600,
            "spacing": 1.2,
            "upper": False,
            "color": "#faf3e6",
            "accent_bar": False,
            "align": "center",
        },
        "shader": {
            "inset": 16, "radius": 5, "frame_w": 6.8, "fit": 1,
            "angle": 7.8, "lift": 0.022, "parallax": 0.040,
            "glare": 0.36, "foil": 0.0, "shadow": 0.80, "glow": 0.22,
            "vignette": 0.24, "scan": 0.0,
            "frame_a": "#ecc981", "frame_b": "#8f6a2e", "glow_color": "#d8ae60",
        },
    },
    "ember": {
        "name": "Forged Ember",
        "short": "Ember",
        "style_id": 4,
        "swatch": ("#ff6a2b", "#ffb84d"),
        "light_mode": False,
        "bg_center": "#1b110e",
        "bg_edge": "#090606",
        "bg_grid": 0.03,
        "plate": "#110c0a",
        "accent": "#ff6a2b",
        "accent2": "#ffb84d",
        "text": "#fff2e8",
        "text_dim": "#a38779",
        "topbar": ("#120c0a", "#0c0807"),
        "topbar_line": "rgba(255,106,43,0.20)",
        "ui_font": "Segoe UI Variable Display",
        "chip_radius": 5,
        "title": {
            "font": "Segoe UI Variable Display",
            "size": 14.5,
            "weight": 700,
            "spacing": 2.0,
            "upper": True,
            "color": "#fff4eb",
            "accent_bar": True,
            "align": "left",
        },
        "shader": {
            "inset": 16, "radius": 13, "frame_w": 6.4, "fit": 1,
            "angle": 9.0, "lift": 0.026, "parallax": 0.046,
            "glare": 0.40, "foil": 0.0, "shadow": 0.78, "glow": 0.40,
            "vignette": 0.18, "scan": 0.0,
            "frame_a": "#ff6a2b", "frame_b": "#ffc252", "glow_color": "#ff5e24",
        },
    },
    "studio": {
        "name": "Ceramic Gallery",
        "short": "Studio",
        "style_id": 5,
        "swatch": ("#ffffff", "#3b5bfd"),
        "light_mode": True,
        "bg_center": "#f3f2ed",
        "bg_edge": "#dddbd2",
        "bg_grid": 0.0,
        "plate": "#e9e7e0",
        "accent": "#3b5bfd",
        "accent2": "#1e293b",
        "text": "#14171f",
        "text_dim": "#68707d",
        "topbar": ("#f5f4f0", "#eceae3"),
        "topbar_line": "rgba(15,23,42,0.09)",
        "ui_font": "Segoe UI Variable Display",
        "chip_radius": 9,
        "title": {
            "font": "Segoe UI Semibold",
            "size": 15.0,
            "weight": 600,
            "spacing": 0.3,
            "upper": False,
            "color": "#ffffff",
            "accent_bar": False,
            "align": "center",
        },
        "shader": {
            "inset": 17, "radius": 18, "frame_w": 7.5, "fit": 1,
            "angle": 8.5, "lift": 0.026, "parallax": 0.046,
            "glare": 0.44, "foil": 0.0, "shadow": 0.42, "glow": 0.0,
            "vignette": 0.08, "scan": 0.0,
            "frame_a": "#ffffff", "frame_b": "#e6e4dc", "glow_color": "#3b5bfd",
        },
    },
}

DESIGN_ORDER = ["obsidian", "cyber", "prism", "cinema", "ember", "studio"]

_LEGACY_DESIGN_MAP = {
    "neon": "prism",
    "aurora": "obsidian",
    "monolith": "ember",
    "holo": "cinema",
    "classic": "obsidian",
}

_RGBA_RE = re.compile(r"rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+)\s*)?\)")


def qcolor(value) -> QColor:
    """QColor from '#hex', a colour name or a CSS 'rgba(r,g,b,a)' string."""
    if isinstance(value, QColor):
        return QColor(value)
    m = _RGBA_RE.fullmatch(str(value).strip())
    if m:
        r, g, b = (int(float(x)) for x in m.groups()[:3])
        a = float(m.group(4)) if m.group(4) is not None else 1.0
        c = QColor(r, g, b)
        c.setAlphaF(max(0.0, min(1.0, a)))
        return c
    return QColor(value)


def resolve_design(design_id: str, palette_id: str) -> dict:
    """A deep copy of the design."""
    design_id = _LEGACY_DESIGN_MAP.get(design_id, design_id)
    if design_id not in DESIGNS:
        design_id = DESIGN_ORDER[0]
    d = copy.deepcopy(DESIGNS[design_id])
    d["id"] = design_id
    d["key"] = design_id
    return d


def menu_stylesheet(d: dict) -> str:
    light = bool(d.get("light_mode"))
    plate = qcolor(d["plate"])
    bg = "#ffffff" if light else plate.lighter(145).name()
    accent = qcolor(d["accent"])
    border = QColor(15, 23, 42, 34) if light else QColor(255, 255, 255, 34)
    sep = QColor(15, 23, 42, 20) if light else QColor(255, 255, 255, 22)
    hover_bg = QColor(accent)
    hover_bg.setAlphaF(0.14 if light else 0.24)
    hover_text = qcolor(d["text"]).name()
    radius = 6 if d["chip_radius"] <= 5 else 10
    font = d.get("ui_font", "Segoe UI Variable Display")
    return f"""
        QMenu {{
            background-color: {bg};
            color: {qcolor(d['text']).name()};
            border: 1px solid {border.name(QColor.NameFormat.HexArgb)};
            border-radius: {radius}px;
            padding: 6px;
            font-family: "{font}";
            font-size: 9.5pt;
        }}
        QMenu::item {{
            padding: 6px 26px 6px 22px;
            border-radius: {max(3, radius - 4)}px;
        }}
        QMenu::item:selected {{
            background-color: {hover_bg.name(QColor.NameFormat.HexArgb)};
            color: {hover_text};
        }}
        QMenu::item:disabled {{
            color: {qcolor(d['text_dim']).name()};
        }}
        QMenu::separator {{
            height: 1px;
            background: {sep.name(QColor.NameFormat.HexArgb)};
            margin: 5px 8px;
        }}
        QMenu::indicator {{ width: 12px; height: 12px; left: 6px; }}
    """
