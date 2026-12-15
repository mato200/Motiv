use egui::{Color32, Stroke, Visuals};

#[derive(Debug, Clone, Copy)]
pub struct Design {
    pub id: &'static str,
    pub name: &'static str,
    pub short: &'static str,
    pub light_mode: bool,
    pub bg_center: Color32,
    pub bg_edge: Color32,
    pub plate: Color32,
    pub card_bg: Color32,
    pub accent: Color32,
    pub accent2: Color32,
    pub text: Color32,
    pub text_dim: Color32,
    pub topbar_bg: Color32,
    pub topbar_border: Color32,
    pub card_radius: f32,
    pub chip_radius: f32,
    pub border_width: f32,
    pub title_upper: bool,
}

const fn rgb(r: u8, g: u8, b: u8) -> Color32 {
    Color32::from_rgb(r, g, b)
}

const fn rgba(r: u8, g: u8, b: u8, a: u8) -> Color32 {
    Color32::from_rgba_premultiplied(r, g, b, a)
}

pub const DESIGNS: &[Design] = &[
    Design {
        id: "obsidian",
        name: "Liquid Glass",
        short: "Glass",
        light_mode: false,
        bg_center: rgb(17, 23, 38),
        bg_edge: rgb(6, 8, 14),
        plate: rgb(13, 18, 28),
        card_bg: rgb(15, 20, 32),
        accent: rgb(118, 169, 255),
        accent2: rgb(56, 189, 248),
        text: rgb(244, 247, 255),
        text_dim: rgb(141, 153, 178),
        topbar_bg: rgb(10, 13, 21),
        topbar_border: rgba(130, 175, 255, 38),
        card_radius: 12.0,
        chip_radius: 8.0,
        border_width: 1.5,
        title_upper: false,
    },
    Design {
        id: "cyber",
        name: "Cyber Visor",
        short: "Visor",
        light_mode: false,
        bg_center: rgb(15, 19, 27),
        bg_edge: rgb(6, 7, 11),
        plate: rgb(10, 13, 19),
        card_bg: rgb(12, 16, 24),
        accent: rgb(0, 229, 255),
        accent2: rgb(255, 77, 141),
        text: rgb(235, 251, 255),
        text_dim: rgb(124, 148, 163),
        topbar_bg: rgb(11, 14, 20),
        topbar_border: rgba(0, 229, 255, 50),
        card_radius: 6.0,
        chip_radius: 4.0,
        border_width: 1.6,
        title_upper: true,
    },
    Design {
        id: "prism",
        name: "Prism Collector",
        short: "Prism",
        light_mode: false,
        bg_center: rgb(21, 18, 38),
        bg_edge: rgb(7, 7, 14),
        plate: rgb(16, 14, 28),
        card_bg: rgb(18, 16, 32),
        accent: rgb(196, 181, 253),
        accent2: rgb(103, 232, 249),
        text: rgb(247, 245, 255),
        text_dim: rgb(154, 150, 186),
        topbar_bg: rgb(13, 11, 24),
        topbar_border: rgba(196, 181, 253, 46),
        card_radius: 11.0,
        chip_radius: 9.0,
        border_width: 1.8,
        title_upper: false,
    },
    Design {
        id: "cinema",
        name: "Gilded Cinema",
        short: "Cinema",
        light_mode: false,
        bg_center: rgb(29, 23, 18),
        bg_edge: rgb(9, 7, 6),
        plate: rgb(20, 16, 13),
        card_bg: rgb(22, 18, 14),
        accent: rgb(226, 190, 120),
        accent2: rgb(181, 139, 67),
        text: rgb(247, 240, 228),
        text_dim: rgb(156, 143, 125),
        topbar_bg: rgb(18, 14, 11),
        topbar_border: rgba(226, 190, 120, 48),
        card_radius: 5.0,
        chip_radius: 5.0,
        border_width: 1.8,
        title_upper: false,
    },
    Design {
        id: "ember",
        name: "Forged Ember",
        short: "Ember",
        light_mode: false,
        bg_center: rgb(27, 17, 14),
        bg_edge: rgb(9, 6, 6),
        plate: rgb(19, 13, 11),
        card_bg: rgb(22, 15, 13),
        accent: rgb(255, 106, 43),
        accent2: rgb(255, 184, 77),
        text: rgb(255, 242, 232),
        text_dim: rgb(163, 135, 121),
        topbar_bg: rgb(18, 12, 10),
        topbar_border: rgba(255, 106, 43, 52),
        card_radius: 8.0,
        chip_radius: 5.0,
        border_width: 1.8,
        title_upper: true,
    },
    Design {
        id: "studio",
        name: "Ceramic Gallery",
        short: "Studio",
        light_mode: true,
        bg_center: rgb(243, 242, 237),
        bg_edge: rgb(221, 219, 210),
        plate: rgb(255, 255, 255),
        card_bg: rgb(250, 249, 246),
        accent: rgb(59, 91, 253),
        accent2: rgb(30, 41, 59),
        text: rgb(20, 23, 31),
        text_dim: rgb(104, 112, 125),
        topbar_bg: rgb(245, 244, 240),
        topbar_border: rgba(15, 23, 42, 26),
        card_radius: 12.0,
        chip_radius: 8.0,
        border_width: 1.4,
        title_upper: false,
    },
];

pub fn resolve_design(id: &str) -> &'static Design {
    let mapped = match id {
        "neon" => "prism",
        "aurora" | "classic" => "obsidian",
        "monolith" => "ember",
        "holo" => "cinema",
        other => other,
    };
    DESIGNS
        .iter()
        .find(|d| d.id == mapped)
        .unwrap_or(&DESIGNS[0])
}

pub fn cycle_design(current_id: &str, step: isize) -> &'static Design {
    let idx = DESIGNS
        .iter()
        .position(|d| d.id == current_id)
        .unwrap_or(0) as isize;
    let len = DESIGNS.len() as isize;
    let next = ((idx + step) % len + len) % len;
    &DESIGNS[next as usize]
}

pub fn apply_egui_visuals(ctx: &egui::Context, d: &Design) {
    let mut visuals = if d.light_mode {
        Visuals::light()
    } else {
        Visuals::dark()
    };

    visuals.window_fill = d.plate;
    visuals.panel_fill = d.bg_edge;
    visuals.faint_bg_color = d.card_bg;
    visuals.extreme_bg_color = d.bg_edge;
    visuals.override_text_color = Some(d.text);
    visuals.selection.bg_fill = d.accent.linear_multiply(0.32);
    visuals.selection.stroke = Stroke::new(1.0_f32, d.accent);
    visuals.widgets.noninteractive.bg_fill = d.plate;
    visuals.widgets.noninteractive.fg_stroke = Stroke::new(1.0_f32, d.text);
    visuals.widgets.inactive.bg_fill = if d.light_mode {
        Color32::from_rgb(233, 231, 224)
    } else {
        Color32::from_rgba_unmultiplied(255, 255, 255, 16)
    };
    visuals.widgets.inactive.fg_stroke = Stroke::new(1.0_f32, d.text);
    visuals.widgets.hovered.bg_fill = d.accent.linear_multiply(0.28);
    visuals.widgets.hovered.fg_stroke = Stroke::new(1.0_f32, d.text);
    visuals.widgets.active.bg_fill = d.accent.linear_multiply(0.45);
    visuals.widgets.active.fg_stroke = Stroke::new(1.0_f32, d.text);
    visuals.window_stroke = Stroke::new(1.0_f32, d.topbar_border);
    visuals.popup_shadow = egui::epaint::Shadow {
        offset: [0, 8],
        blur: 24,
        spread: 0,
        color: Color32::from_black_alpha(if d.light_mode { 45 } else { 150 }),
    };

    ctx.set_visuals(visuals);
}
