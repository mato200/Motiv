use crate::designs::{self, Design, DESIGNS};
use crate::dpi_fix;
use crate::library::{extract_game_from_path, generate_game_id};
use crate::models::{
    load_games, load_settings, save_games, save_settings, AppPaths, AppSettings, CardAspect,
    CarouselTransition, DisplayMode, Game, TitlePosition, TrailerSource,
};
use crate::preview_window::{ScreenRect, VideoPreview};
use crate::scraper::{ScrapeEvent, ScrapeJob, ScraperPool};
use crate::textures::TextureCache;
use egui::{
    Align, Color32, CornerRadius, FontId, Id, Layout, Pos2, Rect, RichText, Sense, Stroke,
    StrokeKind, TextureHandle, Ui, Vec2,
};
use raw_window_handle::{HasWindowHandle, RawWindowHandle};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Instant;

const TRANSITION_DURATION_SECS: f32 = 0.85;

#[derive(Default)]
struct CardAnimState {
    hover_level: f32,
    carousel_index: usize,
    prev_index: Option<usize>,
    last_switch_time: f64,
    transition_start: Option<f64>,
    ken_burns_seed: f32,
    /// Temporarily browsed gameplay screenshot index when scrolling over a hovered card in Covers mode.
    hover_shot_index: Option<usize>,
    last_rect: Option<Rect>,
}

struct HoverTracker {
    game_id: String,
    started_at: Instant,
    triggered: bool,
}

struct FallbackPreview {
    game_id: String,
    center: Pos2,
    size: Vec2,
    opened_at: Instant,
}

struct CustomUrlModal {
    game_id: String,
    game_name: String,
    url_input: String,
}

struct AddByNameModal {
    name_input: String,
}

pub struct MotivApp {
    paths: AppPaths,
    settings: AppSettings,
    games: Vec<Game>,
    mpv_path: Option<PathBuf>,
    ytdlp_path: Option<PathBuf>,
    main_hwnd: isize,
    last_ppp: f32,

    scraper: ScraperPool,
    textures: TextureCache,
    scraping_ids: HashSet<String>,
    scrape_errors: HashMap<String, String>,

    cards: HashMap<String, CardAnimState>,
    hover_tracker: Option<HoverTracker>,
    scroll_video_pause: Option<(String, Instant)>,
    active_preview: Option<VideoPreview>,
    fallback_preview: Option<FallbackPreview>,
    preview_cooldown_until: Option<Instant>,

    search_query: String,
    show_settings_panel: bool,
    show_carousel_popover: bool,
    custom_url_modal: Option<CustomUrlModal>,
    add_name_modal: Option<AddByNameModal>,
    status_toast: Option<(String, Instant)>,

    scroll_accum: f32,
    prev_alt_down: bool,
    alt_used_with_combo: bool,
    start_time: Instant,
    last_frame_time: Instant,
    applied_design_id: String,
}

impl MotivApp {
    pub fn new(cc: &eframe::CreationContext<'_>) -> Self {
        let paths = AppPaths::detect();
        let settings = load_settings(&paths);
        let games = load_games(&paths);
        let mpv_path = paths.find_mpv();
        let ytdlp_path = paths.find_ytdlp();

        let design = designs::resolve_design(&settings.design);
        designs::apply_egui_visuals(&cc.egui_ctx, design);

        let scraper = ScraperPool::new(paths.clone(), cc.egui_ctx.clone());
        let textures = TextureCache::new(cc.egui_ctx.clone());

        let main_hwnd = cc
            .window_handle()
            .ok()
            .and_then(|wh| match wh.as_raw() {
                RawWindowHandle::Win32(h) => Some(h.hwnd.get()),
                _ => None,
            })
            .unwrap_or(0);
        dpi_fix::install_dpi_drag_fix(main_hwnd);

        let now = Instant::now();
        let mut app = Self {
            paths,
            settings,
            games,
            mpv_path,
            ytdlp_path,
            main_hwnd,
            last_ppp: cc.egui_ctx.pixels_per_point(),
            scraper,
            textures,
            scraping_ids: HashSet::new(),
            scrape_errors: HashMap::new(),
            cards: HashMap::new(),
            hover_tracker: None,
            scroll_video_pause: None,
            active_preview: None,
            fallback_preview: None,
            preview_cooldown_until: None,
            search_query: String::new(),
            show_settings_panel: false,
            show_carousel_popover: false,
            custom_url_modal: None,
            add_name_modal: None,
            status_toast: None,
            scroll_accum: 0.0,
            prev_alt_down: false,
            alt_used_with_combo: false,
            start_time: now,
            last_frame_time: now,
            applied_design_id: design.id.to_string(),
        };

        // Initialize carousel stagger seeds & queue scraping for any games missing covers/screenshots
        app.init_cards_and_queue_missing();
        app
    }

    fn effective_proxy(&self) -> String {
        let trimmed = self.settings.proxy_url.trim();
        if !trimmed.is_empty() {
            return trimmed.to_string();
        }
        std::env::var("HTTPS_PROXY")
            .ok()
            .filter(|s| !s.is_empty())
            .or_else(|| std::env::var("HTTP_PROXY").ok().filter(|s| !s.is_empty()))
            .unwrap_or_default()
    }

    fn init_cards_and_queue_missing(&mut self) {
        let interval = self.settings.carousel_interval_secs as f64;
        let proxy = self.effective_proxy();
        for (idx, game) in self.games.iter().enumerate() {
            let stagger = if self.settings.carousel_stagger {
                -((idx as f64 * 0.73) % interval.max(1.0))
            } else {
                0.0
            };
            self.cards.entry(game.id.clone()).or_insert(CardAnimState {
                hover_level: 0.0,
                carousel_index: 0,
                prev_index: None,
                last_switch_time: stagger,
                transition_start: None,
                ken_burns_seed: ((idx as f32) * 1.618).fract(),
                hover_shot_index: None,
                last_rect: None,
            });

            if game.needs_scrape() && !self.scraping_ids.contains(&game.id) {
                self.scraping_ids.insert(game.id.clone());
                self.scraper.enqueue(ScrapeJob {
                    game_id: game.id.clone(),
                    game_name: game.name.clone(),
                    steam_app_id: game.steam_app_id,
                    force: false,
                    proxy_url: proxy.clone(),
                });
            }
        }
    }

    fn set_toast(&mut self, msg: impl Into<String>) {
        self.status_toast = Some((msg.into(), Instant::now()));
    }

    fn enqueue_scrape(&mut self, game_id: &str, force: bool) {
        let Some(game) = self.games.iter().find(|g| g.id == game_id) else {
            return;
        };
        self.scrape_errors.remove(game_id);
        self.scraping_ids.insert(game_id.to_string());
        self.scraper.enqueue(ScrapeJob {
            game_id: game.id.clone(),
            game_name: game.name.clone(),
            steam_app_id: game.steam_app_id,
            force,
            proxy_url: self.effective_proxy(),
        });
    }

    fn add_game_from_path(&mut self, path: &Path) -> bool {
        let Some(extracted) = extract_game_from_path(path) else {
            return false;
        };
        let game_id = generate_game_id(&extracted.name);
        if game_id.is_empty() || self.games.iter().any(|g| g.id == game_id) {
            self.set_toast(format!("'{}' is already in your library", extracted.name));
            return false;
        }
        let mut game = Game::new(
            game_id.clone(),
            extracted.name.clone(),
            extracted.shortcut_path,
            extracted.steam_app_id,
        );
        if let Some(local_trailer) = self.paths.find_trailer_file(&game_id, 0) {
            game.trailer_path = Some(local_trailer.to_string_lossy().into_owned());
        }
        self.games.push(game);
        save_games(&self.paths, &self.games);
        self.init_cards_and_queue_missing();
        self.set_toast(format!("Added '{}' — scraping artwork...", extracted.name));
        true
    }

    fn add_game_by_name(&mut self, raw_name: &str) -> bool {
        let name = raw_name.trim();
        if name.is_empty() {
            return false;
        }
        let game_id = generate_game_id(name);
        if game_id.is_empty() || self.games.iter().any(|g| g.id == game_id) {
            self.set_toast(format!("'{name}' is already in your library"));
            return false;
        }
        let mut game = Game::new(game_id.clone(), name.to_string(), String::new(), None);
        if let Some(local_trailer) = self.paths.find_trailer_file(&game_id, 0) {
            game.trailer_path = Some(local_trailer.to_string_lossy().into_owned());
        }
        self.games.push(game);
        save_games(&self.paths, &self.games);
        self.init_cards_and_queue_missing();
        self.set_toast(format!("Added '{name}' — scraping artwork..."));
        true
    }

    fn remove_game(&mut self, game_id: &str, delete_media: bool) {
        if self.active_preview.as_ref().map(|p| p.game_id()) == Some(game_id) {
            self.close_preview();
        }
        if let Some(pos) = self.games.iter().position(|g| g.id == game_id) {
            let game = self.games.remove(pos);
            self.cards.remove(game_id);
            self.scraping_ids.remove(game_id);
            self.scrape_errors.remove(game_id);
            if delete_media {
                if let Some(cov) = game.existing_cover() {
                    self.textures.invalidate(&cov);
                    let _ = fs::remove_file(cov);
                }
                let sdir = self.paths.game_screenshots_dir(game_id);
                if sdir.is_dir() {
                    for p in game.existing_screenshots() {
                        self.textures.invalidate(&p);
                    }
                    let _ = fs::remove_dir_all(sdir);
                }
                if let Some(ref tp) = game.trailer_path {
                    let _ = fs::remove_file(tp);
                }
            }
            save_games(&self.paths, &self.games);
            self.set_toast(format!("Removed '{}'", game.name));
        }
    }

    fn set_custom_cover(&mut self, game_id: &str) {
        let picked = rfd::FileDialog::new()
            .set_title("Choose Cover Image")
            .add_filter("Images", &["jpg", "jpeg", "png", "webp", "bmp"])
            .pick_file();
        let Some(src_path) = picked else {
            return;
        };
        let dest = self.paths.cover_path_for(game_id, "jpg");
        match fs::read(&src_path).and_then(|bytes| {
            let img = image::load_from_memory(&bytes)
                .map_err(|e| std::io::Error::new(std::io::ErrorKind::InvalidData, e))?;
            img.to_rgb8()
                .save_with_format(&dest, image::ImageFormat::Jpeg)
                .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))
        }) {
            Ok(()) => {
                self.textures.invalidate(&dest);
                if let Some(g) = self.games.iter_mut().find(|g| g.id == game_id) {
                    g.cover_path = Some(dest.to_string_lossy().into_owned());
                }
                save_games(&self.paths, &self.games);
                self.set_toast("Updated custom cover image");
            }
            Err(e) => {
                self.set_toast(format!("Failed to set cover: {e}"));
            }
        }
    }

    fn poll_scraper_events(&mut self) {
        let mut dirty = false;
        for ev in self.scraper.drain_events() {
            match ev {
                ScrapeEvent::Started { game_id } => {
                    self.scraping_ids.insert(game_id);
                }
                ScrapeEvent::CoverReady {
                    game_id,
                    cover_path,
                    steam_app_id,
                } => {
                    self.textures.invalidate(&cover_path);
                    self.textures.prefetch(&cover_path);
                    if let Some(g) = self.games.iter_mut().find(|g| g.id == game_id) {
                        g.cover_path = Some(cover_path.to_string_lossy().into_owned());
                        if steam_app_id.is_some() {
                            g.steam_app_id = steam_app_id;
                        }
                        dirty = true;
                    }
                }
                ScrapeEvent::ScreenshotReady {
                    game_id,
                    screenshot_path,
                } => {
                    self.textures.invalidate(&screenshot_path);
                    if self.settings.display_mode == DisplayMode::Carousel {
                        self.textures.prefetch(&screenshot_path);
                    }
                    if let Some(g) = self.games.iter_mut().find(|g| g.id == game_id) {
                        let s = screenshot_path.to_string_lossy().into_owned();
                        if !g.screenshots.contains(&s) {
                            g.screenshots.push(s);
                            dirty = true;
                        }
                    }
                }
                ScrapeEvent::Finished {
                    game_id,
                    steam_app_id,
                    cover_path,
                    screenshots,
                    videos,
                    year,
                    tag,
                } => {
                    self.scraping_ids.remove(&game_id);
                    if let Some(g) = self.games.iter_mut().find(|g| g.id == game_id) {
                        if steam_app_id.is_some() {
                            g.steam_app_id = steam_app_id;
                        }
                        if let Some(cp) = cover_path {
                            g.cover_path = Some(cp.to_string_lossy().into_owned());
                        }
                        if !screenshots.is_empty() {
                            g.screenshots = screenshots
                                .into_iter()
                                .map(|p| p.to_string_lossy().into_owned())
                                .collect();
                        }
                        if !videos.is_empty() {
                            g.video_urls = videos.iter().map(|v| v.url.clone()).collect();
                            g.sources = videos
                                .into_iter()
                                .map(|v| TrailerSource {
                                    url: v.url,
                                    title: v.title,
                                    downloaded: false,
                                    local_path: None,
                                })
                                .collect();
                            g.current_source_index = 0;
                        }
                        if let Some(y) = year {
                            if g.year.is_empty() {
                                g.year = y;
                            }
                        }
                        if let Some(t) = tag {
                            if g.tag.is_empty() {
                                g.tag = t;
                            }
                        }
                        g.metadata_scraped = true;
                        dirty = true;
                    }
                }
                ScrapeEvent::Error { game_id, message } => {
                    self.scraping_ids.remove(&game_id);
                    self.scrape_errors.insert(game_id, message);
                }
            }
        }
        if dirty {
            save_games(&self.paths, &self.games);
        }
    }

    fn close_preview(&mut self) {
        if let Some(prev) = self.active_preview.take() {
            prev.close();
            self.preview_cooldown_until = Some(Instant::now() + std::time::Duration::from_millis(350));
        }
        if self.fallback_preview.take().is_some() {
            self.preview_cooldown_until = Some(Instant::now() + std::time::Duration::from_millis(250));
        }
        self.hover_tracker = None;
    }

    fn open_video_preview_for(
        &mut self,
        ctx: &egui::Context,
        game_id: &str,
        card_ui_rect: Rect,
        design: &Design,
    ) {
        let Some(game) = self.games.iter().find(|g| g.id == game_id).cloned() else {
            return;
        };

        // Close any existing preview cleanly first
        if let Some(prev) = self.active_preview.take() {
            prev.close();
        }
        self.fallback_preview = None;

        if let (Some(mpv_exe), Some(video_src)) = (self.mpv_path.as_ref(), game.best_video_source())
        {
            if let Some(screen_rect) = ui_rect_to_screen_rect(ctx, self.main_hwnd, card_ui_rect) {
                let dpi = ctx.pixels_per_point();
                let proxy = self.effective_proxy();
                let proxy_opt = if proxy.is_empty() { None } else { Some(proxy) };
                let overlay_label = game
                    .best_video_label()
                    .unwrap_or_else(|| game.name.clone());
                if let Some(prev) = VideoPreview::open(
                    game.id.clone(),
                    overlay_label,
                    video_src,
                    mpv_exe,
                    self.ytdlp_path.as_deref(),
                    screen_rect,
                    design,
                    self.settings.hover_video_muted,
                    self.settings.video_start_percent,
                    proxy_opt,
                    dpi,
                ) {
                    self.active_preview = Some(prev);
                    return;
                }
            }
        }

        // Graceful fallback if game has no video or mpv.exe is unavailable:
        // show an enlarged in-window gameplay screenshot preview!
        let avail = ctx.screen_rect();
        let w = (avail.width() * 0.56).clamp(440.0, 760.0);
        let h = w * 9.0 / 16.0;
        let cx = card_ui_rect
            .center()
            .x
            .clamp(avail.left() + w * 0.5 + 16.0, avail.right() - w * 0.5 - 16.0);
        let cy = card_ui_rect
            .center()
            .y
            .clamp(avail.top() + h * 0.5 + 56.0, avail.bottom() - h * 0.5 - 16.0);
        self.fallback_preview = Some(FallbackPreview {
            game_id: game.id,
            center: Pos2::new(cx, cy),
            size: Vec2::new(w, h),
            opened_at: Instant::now(),
        });
    }

    fn toggle_display_mode(&mut self) {
        self.settings.display_mode = match self.settings.display_mode {
            DisplayMode::Covers => DisplayMode::Carousel,
            DisplayMode::Carousel => DisplayMode::Covers,
        };
        save_settings(&self.paths, &self.settings);

        let now_secs = self.start_time.elapsed().as_secs_f64();
        let interval = self.settings.carousel_interval_secs as f64;
        for (idx, game) in self.games.iter().enumerate() {
            if let Some(st) = self.cards.get_mut(&game.id) {
                let offset = if self.settings.carousel_stagger {
                    (idx as f64 * 0.85) % interval.max(1.0)
                } else {
                    0.0
                };
                st.last_switch_time = now_secs - offset;
                st.transition_start = None;
                st.prev_index = None;
            }
            if self.settings.display_mode == DisplayMode::Carousel {
                if let Some(first_ss) = game.existing_screenshots().first() {
                    self.textures.prefetch(first_ss);
                }
            }
        }
    }

    fn set_design(&mut self, ctx: &egui::Context, design_id: &str) {
        let d = designs::resolve_design(design_id);
        self.settings.design = d.id.to_string();
        self.applied_design_id = d.id.to_string();
        designs::apply_egui_visuals(ctx, d);
        save_settings(&self.paths, &self.settings);
    }

    fn handle_shortcuts(&mut self, ctx: &egui::Context) {
        // Don't hijack typing when a text input has focus
        if ctx.wants_keyboard_input() {
            if ctx.input(|i| i.key_pressed(egui::Key::Escape)) {
                self.custom_url_modal = None;
                self.add_name_modal = None;
            }
            return;
        }

        let mut close_req = false;
        let mut toggle_fs = false;
        let mut toggle_mode = false;
        let mut toggle_topbar = false;
        let mut toggle_mute = false;
        let mut cycle_transition = false;
        let mut next_design: Option<String> = None;

        // Detect clean single-tap of the Alt key (without Alt+Tab / Alt+key combos) to toggle the top bar
        let (focused, alt_down, any_other_input) = ctx.input(|i| {
            let other_key = i.events.iter().any(|ev| {
                matches!(
                    ev,
                    egui::Event::Key { pressed: true, .. }
                        | egui::Event::PointerButton { pressed: true, .. }
                )
            });
            (i.focused, i.modifiers.alt, other_key)
        });
        if !focused {
            self.prev_alt_down = false;
            self.alt_used_with_combo = false;
        } else {
            if alt_down {
                if !self.prev_alt_down {
                    self.alt_used_with_combo = false;
                }
                if any_other_input {
                    self.alt_used_with_combo = true;
                }
            } else if self.prev_alt_down && !self.alt_used_with_combo {
                toggle_topbar = true;
            }
            self.prev_alt_down = alt_down;
        }

        ctx.input(|i| {
            if i.key_pressed(egui::Key::Escape) {
                if self.active_preview.is_some() || self.fallback_preview.is_some() {
                    close_req = true;
                } else if self.show_settings_panel || self.show_carousel_popover {
                    self.show_settings_panel = false;
                    self.show_carousel_popover = false;
                } else if self.settings.show_topbar {
                    toggle_topbar = true;
                }
            }
            if i.key_pressed(egui::Key::C) {
                toggle_mode = true;
            }
            if i.key_pressed(egui::Key::T) {
                cycle_transition = true;
            }
            if i.key_pressed(egui::Key::H) {
                toggle_topbar = true;
            }
            if i.key_pressed(egui::Key::M) {
                toggle_mute = true;
            }
            if i.key_pressed(egui::Key::F11) || i.key_pressed(egui::Key::F) {
                toggle_fs = true;
            }
            if i.key_pressed(egui::Key::D) {
                let step = if i.modifiers.shift { -1 } else { 1 };
                next_design = Some(designs::cycle_design(&self.settings.design, step).id.to_string());
            }
            let num_keys = [
                egui::Key::Num1,
                egui::Key::Num2,
                egui::Key::Num3,
                egui::Key::Num4,
                egui::Key::Num5,
                egui::Key::Num6,
            ];
            for (idx, k) in num_keys.iter().enumerate() {
                if i.key_pressed(*k) {
                    if let Some(d) = DESIGNS.get(idx) {
                        next_design = Some(d.id.to_string());
                    }
                }
            }
        });

        if close_req {
            self.close_preview();
        }
        if toggle_mode {
            self.toggle_display_mode();
        }
        if cycle_transition {
            self.settings.carousel_transition = self.settings.carousel_transition.next();
            save_settings(&self.paths, &self.settings);
            self.set_toast(format!(
                "Carousel fade: {}",
                self.settings.carousel_transition.label()
            ));
        }
        if toggle_topbar {
            self.settings.show_topbar = !self.settings.show_topbar;
            if !self.settings.show_topbar {
                self.show_settings_panel = false;
                self.show_carousel_popover = false;
            }
            save_settings(&self.paths, &self.settings);
        }
        if toggle_mute {
            self.settings.hover_video_muted = !self.settings.hover_video_muted;
            save_settings(&self.paths, &self.settings);
            self.set_toast(if self.settings.hover_video_muted {
                "Hover preview audio: Muted"
            } else {
                "Hover preview audio: Unmuted"
            });
        }
        if toggle_fs {
            let is_fs = ctx.input(|i| i.viewport().fullscreen.unwrap_or(false));
            ctx.send_viewport_cmd(egui::ViewportCommand::Fullscreen(!is_fs));
        }
        if let Some(did) = next_design {
            self.set_design(ctx, &did);
        }
    }

    fn handle_dropped_files(&mut self, ctx: &egui::Context) {
        let dropped: Vec<PathBuf> = ctx.input(|i| {
            i.raw
                .dropped_files
                .iter()
                .filter_map(|f| f.path.clone())
                .collect()
        });
        if dropped.is_empty() {
            return;
        }
        let mut added_count = 0usize;
        for path in dropped {
            if self.add_game_from_path(&path) {
                added_count += 1;
            }
        }
        if added_count > 1 {
            self.set_toast(format!(
                "Added {added_count} games — scraping covers & gameplay screenshots..."
            ));
        }
    }

    fn paint_backdrop(&self, ui: &Ui, rect: Rect, design: &Design) {
        let painter = ui.painter();
        painter.rect_filled(rect, 0.0, design.bg_edge);

        // Subtle atmospheric radial center glow
        let center = rect.center();
        let max_r = rect.width().max(rect.height()) * 0.65;
        let steps = 5;
        for i in (0..steps).rev() {
            let t = (i + 1) as f32 / steps as f32;
            let r = max_r * t;
            let alpha = ((1.0 - t) * 42.0) as u8;
            let c = Color32::from_rgba_unmultiplied(
                design.bg_center.r(),
                design.bg_center.g(),
                design.bg_center.b(),
                alpha,
            );
            painter.circle_filled(center, r, c);
        }
    }

    fn draw_topbar(&mut self, ctx: &egui::Context, design: &Design) {
        egui::TopBottomPanel::top("motiv_topbar")
            .frame(
                egui::Frame::NONE
                    .fill(design.topbar_bg)
                    .stroke(Stroke::new(1.0_f32, design.topbar_border))
                    .inner_margin(egui::Margin::symmetric(14, 9)),
            )
            .show(ctx, |ui| {
                ui.horizontal(|ui| {
                    // Brand + count
                    ui.label(
                        RichText::new("MOTIV")
                            .font(FontId::proportional(15.5))
                            .strong()
                            .color(design.accent),
                    );
                    ui.add_space(4.0);
                    let count_str = if self.scraping_ids.is_empty() {
                        format!(
                            "{} game{}",
                            self.games.len(),
                            if self.games.len() == 1 { "" } else { "s" }
                        )
                    } else {
                        format!(
                            "{} games · scraping {}...",
                            self.games.len(),
                            self.scraping_ids.len()
                        )
                    };
                    ui.label(RichText::new(count_str).size(12.0).color(design.text_dim));

                    ui.add_space(12.0);

                    // Quick search box
                    let search_te = egui::TextEdit::singleline(&mut self.search_query)
                        .hint_text("Filter games...")
                        .desired_width(150.0);
                    ui.add(search_te);
                    if !self.search_query.is_empty() && ui.small_button("×").clicked() {
                        self.search_query.clear();
                    }

                    ui.add_space(6.0);

                    // Quick "+ Add" button
                    if ui
                        .add(
                            egui::Button::new(RichText::new("+ Add").size(12.0))
                                .corner_radius(CornerRadius::same(design.chip_radius as u8)),
                        )
                        .on_hover_text("Add a game by title (or drag & drop folders/.exe/.lnk anywhere)")
                        .clicked()
                    {
                        self.add_name_modal = Some(AddByNameModal {
                            name_input: String::new(),
                        });
                    }

                    // Right-aligned global controls (corner mode switcher + carousel options + settings)
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        // Settings button
                        let gear_btn = egui::Button::new(RichText::new("⚙").size(14.0))
                            .fill(if self.show_settings_panel {
                                design.accent.linear_multiply(0.32)
                            } else {
                                Color32::TRANSPARENT
                            })
                            .stroke(Stroke::new(1.0_f32, design.topbar_border))
                            .corner_radius(CornerRadius::same(design.chip_radius as u8));
                        if ui
                            .add(gear_btn)
                            .on_hover_text("Settings, themes & proxy")
                            .clicked()
                        {
                            self.show_settings_panel = !self.show_settings_panel;
                            self.show_carousel_popover = false;
                        }

                        ui.add_space(4.0);

                        // PROMINENT CORNER TOGGLE: Static Covers <-> Gameplay Carousel Wallpaper
                        let is_carousel = self.settings.display_mode == DisplayMode::Carousel;
                        let mode_label = if is_carousel {
                            "🎞 Gameplay Carousel"
                        } else {
                            "🖼 Static Covers"
                        };
                        let mode_fill = if is_carousel {
                            design.accent.linear_multiply(0.35)
                        } else {
                            design.plate
                        };
                        let mode_stroke = Stroke::new(
                            1.2_f32,
                            if is_carousel {
                                design.accent
                            } else {
                                design.topbar_border
                            },
                        );
                        let mode_btn = egui::Button::new(
                            RichText::new(mode_label)
                                .size(12.5)
                                .strong()
                                .color(design.text),
                        )
                        .fill(mode_fill)
                        .stroke(mode_stroke)
                        .corner_radius(CornerRadius::same(design.chip_radius as u8));

                        if ui
                            .add(mode_btn)
                            .on_hover_text("Switch between Static Cover Titles and Gameplay Screenshot Carousel (Shortcut: C)")
                            .clicked()
                        {
                            self.toggle_display_mode();
                        }

                        // Carousel fade + timing quick controls right next to the corner button!
                        if is_carousel {
                            ui.add_space(4.0);
                            let opts_label = format!(
                                "{} · {:.0}s ▾",
                                self.settings.carousel_transition.label(),
                                self.settings.carousel_interval_secs
                            );
                            let opts_btn = egui::Button::new(
                                RichText::new(opts_label).size(12.0).color(design.text),
                            )
                            .fill(if self.show_carousel_popover {
                                design.accent.linear_multiply(0.28)
                            } else {
                                Color32::TRANSPARENT
                            })
                            .stroke(Stroke::new(1.0_f32, design.topbar_border))
                            .corner_radius(CornerRadius::same(design.chip_radius as u8));
                            if ui
                                .add(opts_btn)
                                .on_hover_text("Choose carousel fade effect, interval & aspect")
                                .clicked()
                            {
                                self.show_carousel_popover = !self.show_carousel_popover;
                                self.show_settings_panel = false;
                            }
                        }

                        ui.add_space(8.0);

                        // Compact design dots (1-6)
                        let mut picked_design: Option<&'static str> = None;
                        for d in DESIGNS.iter().rev() {
                            let active = d.id == design.id;
                            let chip = egui::Button::new(
                                RichText::new(d.short).size(11.0).color(if active {
                                    design.text
                                } else {
                                    design.text_dim
                                }),
                            )
                            .fill(if active {
                                design.accent.linear_multiply(0.26)
                            } else {
                                Color32::TRANSPARENT
                            })
                            .stroke(if active {
                                Stroke::new(1.0_f32, design.accent)
                            } else {
                                Stroke::NONE
                            })
                            .corner_radius(CornerRadius::same(design.chip_radius as u8));
                            if ui.add(chip).on_hover_text(d.name).clicked() {
                                picked_design = Some(d.id);
                            }
                        }
                        if let Some(did) = picked_design {
                            self.set_design(ctx, did);
                        }
                    });
                });
            });
    }

    /// Minimal low-profile corner icon button when topbar is hidden (Alt or right-click empty area opens full bar).
    fn draw_floating_corner_pill(&mut self, ctx: &egui::Context, design: &Design) {
        let is_carousel = self.settings.display_mode == DisplayMode::Carousel;
        egui::Area::new(Id::new("motiv_corner_toggle"))
            .anchor(egui::Align2::RIGHT_TOP, Vec2::new(-12.0, 12.0))
            .show(ctx, |ui| {
                let icon = if is_carousel { "🎞" } else { "🖼" };
                let btn = egui::Button::new(RichText::new(icon).size(15.0))
                    .fill(Color32::from_rgba_unmultiplied(
                        design.topbar_bg.r(),
                        design.topbar_bg.g(),
                        design.topbar_bg.b(),
                        145,
                    ))
                    .stroke(Stroke::new(1.0_f32, design.topbar_border))
                    .corner_radius(CornerRadius::same(8));
                if ui
                    .add(btn)
                    .on_hover_text(
                        "Switch Covers / Gameplay Carousel (C)\nPress Alt or right-click empty space to show top bar",
                    )
                    .clicked()
                {
                    self.toggle_display_mode();
                }
            });
    }

    fn draw_carousel_popover(&mut self, ctx: &egui::Context, design: &Design) {
        if !self.show_carousel_popover {
            return;
        }
        let mut changed = false;
        egui::Area::new(Id::new("motiv_carousel_popover"))
            .anchor(egui::Align2::RIGHT_TOP, Vec2::new(-18.0, 52.0))
            .order(egui::Order::Foreground)
            .show(ctx, |ui| {
                egui::Frame::NONE
                    .fill(design.plate)
                    .stroke(Stroke::new(1.0_f32, design.accent.linear_multiply(0.55)))
                    .corner_radius(CornerRadius::same(10))
                    .inner_margin(egui::Margin::same(14))
                    .show(ui, |ui| {
                        ui.set_min_width(270.0);
                        ui.horizontal(|ui| {
                            ui.label(
                                RichText::new("Carousel Wallpaper Options")
                                    .strong()
                                    .size(13.5)
                                    .color(design.text),
                            );
                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                if ui.small_button("×").clicked() {
                                    self.show_carousel_popover = false;
                                }
                            });
                        });
                        ui.separator();

                        ui.label(RichText::new("Fade / Transition Style").size(11.5).color(design.text_dim));
                        ui.add_space(4.0);
                        ui.horizontal_wrapped(|ui| {
                            for &t in CarouselTransition::ALL {
                                let selected = self.settings.carousel_transition == t;
                                if ui.selectable_label(selected, t.label()).clicked() {
                                    self.settings.carousel_transition = t;
                                    changed = true;
                                }
                            }
                        });

                        ui.add_space(10.0);
                        ui.label(
                            RichText::new(format!(
                                "Switch Interval: {:.1}s",
                                self.settings.carousel_interval_secs
                            ))
                            .size(11.5)
                            .color(design.text_dim),
                        );
                        if ui
                            .add(
                                egui::Slider::new(&mut self.settings.carousel_interval_secs, 2.0..=30.0)
                                    .step_by(0.5)
                                    .suffix("s"),
                            )
                            .changed()
                        {
                            changed = true;
                        }
                        ui.horizontal(|ui| {
                            for secs in [3.0f32, 5.0, 8.0, 12.0, 20.0] {
                                let sel = (self.settings.carousel_interval_secs - secs).abs() < 0.2;
                                if ui.selectable_label(sel, format!("{secs:.0}s")).clicked() {
                                    self.settings.carousel_interval_secs = secs;
                                    changed = true;
                                }
                            }
                        });

                        ui.add_space(10.0);
                        if ui
                            .checkbox(&mut self.settings.carousel_stagger, "Stagger card transitions (ripple effect)")
                            .changed()
                        {
                            changed = true;
                        }

                        ui.add_space(8.0);
                        ui.label(RichText::new("Card Aspect Ratio").size(11.5).color(design.text_dim));
                        ui.horizontal(|ui| {
                            for &asp in CardAspect::ALL {
                                let sel = self.settings.card_aspect == asp;
                                if ui.selectable_label(sel, asp.label()).clicked() {
                                    self.settings.card_aspect = asp;
                                    changed = true;
                                }
                            }
                        });
                    });
            });

        if changed {
            save_settings(&self.paths, &self.settings);
            ctx.request_repaint();
        }
    }

    fn draw_settings_panel(&mut self, ctx: &egui::Context, design: &Design) {
        if !self.show_settings_panel {
            return;
        }
        let mut changed = false;
        let mut rescrape_all = false;
        let mut picked_design: Option<&'static str> = None;

        egui::Area::new(Id::new("motiv_settings_popover"))
            .anchor(egui::Align2::RIGHT_TOP, Vec2::new(-14.0, 52.0))
            .order(egui::Order::Foreground)
            .show(ctx, |ui| {
                egui::Frame::NONE
                    .fill(design.plate)
                    .stroke(Stroke::new(1.0_f32, design.accent.linear_multiply(0.55)))
                    .corner_radius(CornerRadius::same(10))
                    .inner_margin(egui::Margin::same(14))
                    .show(ui, |ui| {
                        ui.set_min_width(315.0);
                        ui.horizontal(|ui| {
                            ui.label(RichText::new("Settings").strong().size(14.0).color(design.text));
                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                if ui.small_button("×").clicked() {
                                    self.show_settings_panel = false;
                                }
                            });
                        });
                        ui.separator();

                        let max_h = (ctx.screen_rect().height() - 120.0).max(260.0);
                        egui::ScrollArea::vertical().max_height(max_h).show(ui, |ui| {
                            // Time to show hover gameplay video
                            ui.label(
                                RichText::new(format!(
                                    "Time to Show Video on Hover: {:.1}s",
                                    self.settings.hover_video_delay_secs
                                ))
                                .size(12.0)
                                .color(design.text_dim),
                            );
                            if ui
                                .add(
                                    egui::Slider::new(
                                        &mut self.settings.hover_video_delay_secs,
                                        0.2..=5.0,
                                    )
                                    .step_by(0.1)
                                    .suffix("s"),
                                )
                                .changed()
                            {
                                changed = true;
                            }
                            ui.horizontal(|ui| {
                                for secs in [0.5_f32, 1.0, 1.5, 2.0, 3.0] {
                                    let sel =
                                        (self.settings.hover_video_delay_secs - secs).abs() < 0.05;
                                    if ui.selectable_label(sel, format!("{secs:.1}s")).clicked() {
                                        self.settings.hover_video_delay_secs = secs;
                                        changed = true;
                                    }
                                }
                            });

                            ui.add_space(8.0);
                            // Scroll pause duration for video popup timer
                            ui.label(
                                RichText::new(format!(
                                    "Scroll Pause Video Timer: {:.0}s",
                                    self.settings.scroll_pause_video_secs
                                ))
                                .size(12.0)
                                .color(design.text_dim),
                            );
                            if ui
                                .add(
                                    egui::Slider::new(
                                        &mut self.settings.scroll_pause_video_secs,
                                        0.0..=30.0,
                                    )
                                    .step_by(1.0)
                                    .suffix("s"),
                                )
                                .changed()
                            {
                                changed = true;
                            }
                            ui.horizontal(|ui| {
                                for secs in [2.0_f32, 5.0, 8.0, 10.0, 15.0] {
                                    let sel =
                                        (self.settings.scroll_pause_video_secs - secs).abs() < 0.25;
                                    if ui.selectable_label(sel, format!("{secs:.0}s")).clicked() {
                                        self.settings.scroll_pause_video_secs = secs;
                                        changed = true;
                                    }
                                }
                            });

                            ui.add_space(8.0);
                            // Video start offset % (skip intro logos)
                            ui.label(
                                RichText::new(format!(
                                    "Video Start Position: {:.0}%",
                                    self.settings.video_start_percent
                                ))
                                .size(12.0)
                                .color(design.text_dim),
                            );
                            if ui
                                .add(
                                    egui::Slider::new(
                                        &mut self.settings.video_start_percent,
                                        0.0..=80.0,
                                    )
                                    .step_by(5.0)
                                    .suffix("%"),
                                )
                                .changed()
                            {
                                changed = true;
                            }
                            ui.horizontal(|ui| {
                                for pct in [0.0_f32, 10.0, 15.0, 20.0, 30.0] {
                                    let sel =
                                        (self.settings.video_start_percent - pct).abs() < 1.0;
                                    if ui.selectable_label(sel, format!("{pct:.0}%")).clicked() {
                                        self.settings.video_start_percent = pct;
                                        changed = true;
                                    }
                                }
                            });

                            ui.add_space(4.0);
                            if ui
                                .checkbox(
                                    &mut self.settings.hover_video_muted,
                                    "Mute hover video audio (M)",
                                )
                                .changed()
                            {
                                changed = true;
                            }

                            ui.add_space(10.0);
                            ui.separator();
                            ui.add_space(4.0);

                            // Margins between game windows
                            ui.label(
                                RichText::new(format!(
                                    "Margin Between Game Windows: {:.0} px",
                                    self.settings.card_gap
                                ))
                                .size(12.0)
                                .color(design.text_dim),
                            );
                            if ui
                                .add(
                                    egui::Slider::new(&mut self.settings.card_gap, 0.0..=48.0)
                                        .step_by(1.0)
                                        .suffix(" px"),
                                )
                                .changed()
                            {
                                changed = true;
                            }
                            ui.horizontal(|ui| {
                                for (lbl, px) in
                                    [("None", 0.0_f32), ("Tight", 6.0), ("Normal", 16.0), ("Wide", 28.0)]
                                {
                                    let sel = (self.settings.card_gap - px).abs() < 0.5;
                                    if ui.selectable_label(sel, lbl).clicked() {
                                        self.settings.card_gap = px;
                                        changed = true;
                                    }
                                }
                            });

                            ui.add_space(6.0);
                            ui.label(
                                RichText::new(format!(
                                    "Outer Grid Padding: {:.0} px",
                                    self.settings.grid_padding
                                ))
                                .size(12.0)
                                .color(design.text_dim),
                            );
                            if ui
                                .add(
                                    egui::Slider::new(&mut self.settings.grid_padding, 0.0..=64.0)
                                        .step_by(1.0)
                                        .suffix(" px"),
                                )
                                .changed()
                            {
                                changed = true;
                            }

                            ui.add_space(8.0);
                            ui.label(
                                RichText::new(format!(
                                    "Card Size: {:.0}%",
                                    self.settings.card_scale * 100.0
                                ))
                                .size(12.0)
                                .color(design.text_dim),
                            );
                            if ui
                                .add(egui::Slider::new(&mut self.settings.card_scale, 0.50..=2.00))
                                .changed()
                            {
                                changed = true;
                            }

                            ui.add_space(6.0);
                            ui.label(
                                RichText::new("Card Aspect Ratio")
                                    .size(12.0)
                                    .color(design.text_dim),
                            );
                            ui.horizontal(|ui| {
                                for &asp in CardAspect::ALL {
                                    if ui
                                        .selectable_label(
                                            self.settings.card_aspect == asp,
                                            asp.label(),
                                        )
                                        .clicked()
                                    {
                                        self.settings.card_aspect = asp;
                                        changed = true;
                                    }
                                }
                            });

                            if ui
                                .checkbox(
                                    &mut self.settings.show_titles,
                                    "Show title overlay on cards",
                                )
                                .changed()
                            {
                                changed = true;
                            }
                            if self.settings.show_titles {
                                ui.horizontal(|ui| {
                                    for &pos in TitlePosition::ALL {
                                        if ui
                                            .selectable_label(
                                                self.settings.title_position == pos,
                                                pos.label(),
                                            )
                                            .clicked()
                                        {
                                            self.settings.title_position = pos;
                                            changed = true;
                                        }
                                    }
                                });
                            }

                            ui.add_space(8.0);
                            ui.label(
                                RichText::new("Design Theme (Keys 1–6)")
                                    .size(12.0)
                                    .color(design.text_dim),
                            );
                            ui.horizontal_wrapped(|ui| {
                                for d in DESIGNS {
                                    if ui.selectable_label(d.id == design.id, d.name).clicked() {
                                        picked_design = Some(d.id);
                                    }
                                }
                            });

                            ui.add_space(8.0);
                            ui.label(
                                RichText::new(
                                    "Optional HTTP/SOCKS Proxy (for scraping & streaming)",
                                )
                                .size(11.5)
                                .color(design.text_dim),
                            );
                            let resp = ui.add(
                                egui::TextEdit::singleline(&mut self.settings.proxy_url)
                                    .hint_text("e.g. http://127.0.0.1:1080 (empty = system env)")
                                    .desired_width(285.0),
                            );
                            if resp.changed() {
                                changed = true;
                            }

                            ui.add_space(10.0);
                            ui.separator();
                            ui.horizontal(|ui| {
                                if ui.button("↻ Re-scrape All Artwork").clicked() {
                                    rescrape_all = true;
                                }
                                let mpv_ok = self.mpv_path.is_some();
                                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                    ui.label(
                                        RichText::new(if mpv_ok {
                                            "MPV ready"
                                        } else {
                                            "MPV missing"
                                        })
                                        .size(11.0)
                                        .color(if mpv_ok {
                                            Color32::from_rgb(90, 215, 145)
                                        } else {
                                            Color32::from_rgb(245, 120, 100)
                                        }),
                                    );
                                });
                            });
                        });
                    });
            });

        if let Some(did) = picked_design {
            self.set_design(ctx, did);
        }
        if changed {
            save_settings(&self.paths, &self.settings);
            ctx.request_repaint();
        }
        if rescrape_all {
            self.textures.clear_failed();
            let ids: Vec<String> = self.games.iter().map(|g| g.id.clone()).collect();
            for gid in ids {
                self.enqueue_scrape(&gid, true);
            }
            self.set_toast("Re-scraping covers, screenshots & trailers...");
        }
    }

    fn draw_modals(&mut self, ctx: &egui::Context) {
        // Add by name modal
        let mut add_confirm: Option<String> = None;
        let mut close_add = false;
        if let Some(ref mut modal) = self.add_name_modal {
            egui::Window::new("Add Game")
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_CENTER, Vec2::ZERO)
                .show(ctx, |ui| {
                    ui.label("Enter a game title (or drag & drop a folder, .exe, .lnk, or .url):");
                    ui.add_space(6.0);
                    let te = ui.add(
                        egui::TextEdit::singleline(&mut modal.name_input)
                            .hint_text("e.g. Stardew Valley")
                            .desired_width(280.0),
                    );
                    te.request_focus();
                    let enter = ui.input(|i| i.key_pressed(egui::Key::Enter));
                    ui.add_space(8.0);
                    ui.horizontal(|ui| {
                        if ui.button("Add & Scrape").clicked() || enter {
                            add_confirm = Some(modal.name_input.clone());
                            close_add = true;
                        }
                        if ui.button("Cancel").clicked() {
                            close_add = true;
                        }
                    });
                });
        }
        if close_add {
            self.add_name_modal = None;
        }
        if let Some(name) = add_confirm {
            self.add_game_by_name(&name);
        }

        // Custom Video URL modal
        let mut save_url: Option<(String, String)> = None;
        let mut close_url = false;
        if let Some(ref mut modal) = self.custom_url_modal {
            egui::Window::new(format!("Video URL — {}", modal.game_name))
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_CENTER, Vec2::ZERO)
                .show(ctx, |ui| {
                    ui.label("Paste a direct video URL (MP4/HLS/WebM) or local video path:");
                    ui.add_space(6.0);
                    ui.add(
                        egui::TextEdit::singleline(&mut modal.url_input)
                            .hint_text("https://... or C:\\path\\to\\gameplay.mp4")
                            .desired_width(360.0),
                    );
                    let enter = ui.input(|i| i.key_pressed(egui::Key::Enter));
                    ui.add_space(8.0);
                    ui.horizontal(|ui| {
                        if ui.button("Save").clicked() || enter {
                            save_url = Some((modal.game_id.clone(), modal.url_input.trim().to_string()));
                            close_url = true;
                        }
                        if ui.button("Browse Local Video...").clicked() {
                            if let Some(file) = rfd::FileDialog::new()
                                .set_title("Choose Gameplay Video")
                                .add_filter("Videos", &["mp4", "webm", "mkv", "mov", "avi"])
                                .pick_file()
                            {
                                modal.url_input = file.to_string_lossy().into_owned();
                            }
                        }
                        if ui.button("Cancel").clicked() {
                            close_url = true;
                        }
                    });
                });
        }
        if close_url {
            self.custom_url_modal = None;
        }
        if let Some((gid, url)) = save_url {
            if !url.is_empty() {
                if let Some(g) = self.games.iter_mut().find(|g| g.id == gid) {
                    if Path::new(&url).is_file() {
                        g.trailer_path = Some(url);
                    } else {
                        g.trailer_path = None;
                        g.video_urls.retain(|u| u != &url);
                        g.video_urls.insert(0, url.clone());
                        g.sources.retain(|s| s.url != url);
                        g.sources.insert(
                            0,
                            TrailerSource {
                                url,
                                title: "Custom Video URL".to_string(),
                                downloaded: false,
                                local_path: None,
                            },
                        );
                        g.current_source_index = 0;
                    }
                }
                save_games(&self.paths, &self.games);
                self.set_toast("Updated gameplay video source");
            }
        }
    }

    fn draw_empty_state(&mut self, ui: &mut Ui, design: &Design) {
        let avail = ui.available_rect_before_wrap();
        let center = avail.center();
        let box_size = Vec2::new(480.0_f32.min(avail.width() - 48.0), 260.0);
        let box_rect = Rect::from_center_size(center, box_size);

        let painter = ui.painter();
        painter.rect(
            box_rect,
            CornerRadius::same(16),
            design.plate.linear_multiply(0.85),
            Stroke::new(1.5_f32, design.accent.linear_multiply(0.45)),
            StrokeKind::Inside,
        );

        ui.scope_builder(egui::UiBuilder::new().max_rect(box_rect.shrink(28.0)), |ui| {
            ui.vertical_centered(|ui| {
                ui.add_space(26.0);
                ui.label(
                    RichText::new("Drop Games Here")
                        .size(24.0)
                        .strong()
                        .color(design.text),
                );
                ui.add_space(10.0);
                ui.label(
                    RichText::new(
                        "Drag game folders, executables (.exe), or shortcuts (.lnk / .url)\nonto this window to automatically scrape cover art,\ngameplay screenshots, and hover preview videos.",
                    )
                    .size(13.0)
                    .color(design.text_dim),
                );
                ui.add_space(22.0);
                if ui
                    .add(
                        egui::Button::new(RichText::new("+ Add Game by Name").size(13.5).strong())
                            .fill(design.accent.linear_multiply(0.28))
                            .stroke(Stroke::new(1.0_f32, design.accent))
                            .corner_radius(CornerRadius::same(8)),
                    )
                    .clicked()
                {
                    self.add_name_modal = Some(AddByNameModal {
                        name_input: String::new(),
                    });
                }
            });
        });
    }

    fn draw_game_grid(
        &mut self,
        ctx: &egui::Context,
        ui: &mut Ui,
        design: &Design,
        dt: f32,
        now_secs: f64,
    ) {
        let filter = self.search_query.trim().to_ascii_lowercase();
        let visible_indices: Vec<usize> = self
            .games
            .iter()
            .enumerate()
            .filter(|(_, g)| filter.is_empty() || g.name.to_ascii_lowercase().contains(&filter))
            .map(|(i, _)| i)
            .collect();

        if visible_indices.is_empty() {
            ui.centered_and_justified(|ui| {
                ui.label(
                    RichText::new("No matching games")
                        .size(15.0)
                        .color(design.text_dim),
                );
            });
            return;
        }

        let is_carousel = self.settings.display_mode == DisplayMode::Carousel;
        let ratio_h_over_w = self.settings.card_aspect.ratio_h_over_w(self.settings.display_mode);
        let base_card_w = if ratio_h_over_w > 1.0 {
            // Portrait box covers (like Image 1)
            188.0 * self.settings.card_scale
        } else {
            // Widescreen gameplay cards (like Image 2)
            310.0 * self.settings.card_scale
        };
        let gap = self.settings.card_gap;
        let pad = self.settings.grid_padding;

        let mut hovered_this_frame: Option<(String, Rect)> = None;
        let mut action_launch: Option<String> = None;
        let mut action_preview_now: Option<(String, Rect)> = None;
        let mut action_select_source: Option<(String, usize)> = None;
        let mut action_next_shot: Option<String> = None;
        let mut action_rescrape: Option<String> = None;
        let mut action_custom_cover: Option<String> = None;
        let mut action_custom_video: Option<(String, String)> = None;
        let mut action_open_folder: Option<String> = None;
        let mut action_remove: Option<(String, bool)> = None;

        let mut needs_continuous_repaint = is_carousel;
        let can_interact_cards = self.active_preview.is_none()
            && self.fallback_preview.is_none()
            && self.custom_url_modal.is_none()
            && self.add_name_modal.is_none()
            && !self.show_settings_panel
            && !self.show_carousel_popover;

        let (wheel_steps, shift_held, pointer_pos) = ctx.input(|i| {
            let mut steps: isize = 0;
            let mut point_dy: f32 = 0.0;
            for ev in &i.events {
                if let egui::Event::MouseWheel { unit, delta, .. } = ev {
                    match unit {
                        egui::MouseWheelUnit::Line | egui::MouseWheelUnit::Page => {
                            if delta.y < -0.01 {
                                steps += 1;
                            } else if delta.y > 0.01 {
                                steps -= 1;
                            }
                        }
                        egui::MouseWheelUnit::Point => {
                            point_dy += delta.y;
                        }
                    }
                }
            }
            if point_dy.abs() > 0.01 {
                self.scroll_accum += point_dy;
                let thresh = 28.0;
                while self.scroll_accum <= -thresh {
                    steps += 1;
                    self.scroll_accum += thresh;
                }
                while self.scroll_accum >= thresh {
                    steps -= 1;
                    self.scroll_accum -= thresh;
                }
            }
            (steps, i.modifiers.shift, i.pointer.hover_pos())
        });

        // If the pointer is hovering a card with gameplay screenshots (and Shift is not held),
        // let the mouse wheel cycle that card's gameplay images instead of scrolling the grid.
        let pointer_over_scrollable_card = can_interact_cards
            && !shift_held
            && pointer_pos
                .map(|p| {
                    visible_indices.iter().any(|&gi| {
                        let g = &self.games[gi];
                        !g.screenshots.is_empty()
                            && self
                                .cards
                                .get(&g.id)
                                .and_then(|c| c.last_rect)
                                .map(|r| r.contains(p))
                                .unwrap_or(false)
                    })
                })
                .unwrap_or(false);

        let mut scrolled_hovered_card = false;

        egui::ScrollArea::vertical()
            .auto_shrink([false, false])
            .enable_scrolling(!pointer_over_scrollable_card)
            .show(ui, |ui| {
                let avail_w = (ui.available_width() - pad * 2.0).max(110.0);
                // Size cards directly from `base_card_w` so dragging Card Size updates live pixel-by-pixel!
                let card_w = base_card_w.clamp(100.0, avail_w);
                let cols = (((avail_w + gap) / (card_w + gap)).floor() as usize).max(1);
                let img_h = (card_w * ratio_h_over_w).round();
                let total_h = img_h;

                ui.add_space(pad);

                let rows = (visible_indices.len() + cols - 1) / cols;
                for row in 0..rows {
                    ui.horizontal(|ui| {
                        ui.add_space(pad);
                        for col in 0..cols {
                            let v_idx = row * cols + col;
                            if v_idx >= visible_indices.len() {
                                break;
                            }
                            let game_idx = visible_indices[v_idx];
                            let game = self.games[game_idx].clone();

                            // Advance carousel timers when in Carousel mode
                            let screenshots = game.existing_screenshots();
                            let cover_path = game.existing_cover();
                            let interval = self.settings.carousel_interval_secs as f64;

                            let card_state = self.cards.entry(game.id.clone()).or_default();

                            if is_carousel && screenshots.len() >= 2 {
                                if now_secs - card_state.last_switch_time >= interval {
                                    let old_idx = card_state.carousel_index % screenshots.len();
                                    let new_idx = (old_idx + 1) % screenshots.len();
                                    card_state.prev_index = Some(old_idx);
                                    card_state.carousel_index = new_idx;
                                    card_state.last_switch_time = now_secs;
                                    card_state.transition_start = Some(now_secs);
                                }
                                // Prefetch next image so transitions never pop in late
                                let next_idx = (card_state.carousel_index + 1) % screenshots.len();
                                self.textures.prefetch(&screenshots[next_idx]);
                            }

                            let (rect, response) = ui.allocate_exact_size(
                                Vec2::new(card_w, total_h),
                                Sense::click(),
                            );
                            card_state.last_rect = Some(rect);

                            let is_hovered = response.hovered() && can_interact_cards;

                            // Reset temporary hover-browsed screenshot when leaving card in Covers mode
                            if !is_hovered && !is_carousel && card_state.hover_shot_index.is_some() {
                                card_state.hover_shot_index = None;
                                card_state.prev_index = None;
                                card_state.transition_start = None;
                            }

                            // Hover-scroll: cycle through gameplay images (1 wheel notch = 1 image) & reset hover video timer!
                            if is_hovered
                                && !shift_held
                                && wheel_steps != 0
                                && !screenshots.is_empty()
                            {
                                let len = screenshots.len();
                                let step = wheel_steps;
                                if is_carousel {
                                    let cur = card_state.carousel_index % len;
                                    let next =
                                        ((cur as isize + step).rem_euclid(len as isize)) as usize;
                                    card_state.prev_index = Some(cur);
                                    card_state.carousel_index = next;
                                    card_state.last_switch_time = now_secs;
                                    card_state.transition_start = Some(now_secs);
                                    self.textures.prefetch(&screenshots[(next + 1) % len]);
                                    self.textures
                                        .prefetch(&screenshots[(next + len - 1) % len]);
                                } else {
                                    let (prev, next) = match card_state.hover_shot_index {
                                        None => (None, if step > 0 { 0 } else { len - 1 }),
                                        Some(cur) => {
                                            let cur = cur % len;
                                            let next = ((cur as isize + step)
                                                .rem_euclid(len as isize))
                                                as usize;
                                            (Some(cur), next)
                                        }
                                    };
                                    card_state.prev_index = prev;
                                    card_state.hover_shot_index = Some(next);
                                    card_state.transition_start = Some(now_secs);
                                    self.textures.prefetch(&screenshots[(next + 1) % len]);
                                    self.textures
                                        .prefetch(&screenshots[(next + len - 1) % len]);
                                }
                                scrolled_hovered_card = true;
                                needs_continuous_repaint = true;
                            }

                            // Prefetch first gameplay screenshot on hover so scrolling is instant
                            if is_hovered && !screenshots.is_empty() {
                                self.textures.prefetch(&screenshots[0]);
                                if screenshots.len() > 1 {
                                    self.textures.prefetch(&screenshots[1]);
                                }
                            }

                            // Smooth hover animation
                            let target_hover = if is_hovered { 1.0 } else { 0.0 };
                            let speed = if is_hovered { 12.0 } else { 8.0 };
                            let prev_hl = card_state.hover_level;
                            card_state.hover_level +=
                                (target_hover - card_state.hover_level) * (1.0 - (-speed * dt).exp());
                            if (card_state.hover_level - target_hover).abs() > 0.004 {
                                needs_continuous_repaint = true;
                            } else {
                                card_state.hover_level = target_hover;
                            }
                            let hl = card_state.hover_level;
                            let _ = prev_hl;

                            if is_hovered {
                                hovered_this_frame = Some((game.id.clone(), rect));
                                needs_continuous_repaint = true;
                            }

                            // Check if hover video timer is temporarily paused due to scrolling images
                            let scroll_pause_rem = self
                                .scroll_video_pause
                                .as_ref()
                                .filter(|(pgid, _)| pgid == &game.id)
                                .and_then(|(_, until)| until.checked_duration_since(Instant::now()))
                                .map(|d| d.as_secs_f32());

                            // Hover progress toward gameplay video preview
                            let hover_progress = if scroll_pause_rem.is_some() {
                                0.0
                            } else {
                                self.hover_tracker
                                    .as_ref()
                                    .filter(|ht| ht.game_id == game.id && !ht.triggered)
                                    .map(|ht| {
                                        let elapsed = ht.started_at.elapsed().as_secs_f32();
                                        (elapsed / self.settings.hover_video_delay_secs)
                                            .clamp(0.0, 1.0)
                                    })
                                    .unwrap_or(0.0)
                            };

                            // Slight hover lift
                            let lift = -4.0 * hl;
                            let card_rect = rect.translate(Vec2::new(0.0, lift));
                            let img_rect = Rect::from_min_size(card_rect.min, Vec2::new(card_w, img_h));

                            // Shadow on hover
                            if hl > 0.02 {
                                let shadow_rect = card_rect
                                    .expand(2.0 + 4.0 * hl)
                                    .translate(Vec2::new(0.0, 5.0 * hl));
                                ui.painter().rect_filled(
                                    shadow_rect,
                                    CornerRadius::same((design.card_radius + 3.0) as u8),
                                    Color32::from_black_alpha((95.0 * hl) as u8),
                                );
                            }

                            // Card background plate & full-bleed rounded image corners
                            let cr = CornerRadius::same(design.card_radius as u8);
                            ui.painter().rect_filled(card_rect, cr, design.card_bg);
                            let img_cr = cr;

                            // Choose texture(s) to render
                            let mut drew_image = false;
                            let active_shot_idx = if is_carousel && !screenshots.is_empty() {
                                Some(card_state.carousel_index % screenshots.len())
                            } else if !screenshots.is_empty() {
                                card_state.hover_shot_index.map(|i| i % screenshots.len())
                            } else {
                                None
                            };

                            if let Some(cur_idx) = active_shot_idx {
                                let cur_path = screenshots[cur_idx].clone();
                                let prev_path = card_state
                                    .prev_index
                                    .and_then(|pi| screenshots.get(pi % screenshots.len()))
                                    .cloned();
                                let trans_dur = if card_state.hover_shot_index.is_some() {
                                    0.22 // Snappy feel when manually scrolling gameplay images
                                } else {
                                    TRANSITION_DURATION_SECS
                                };
                                let trans_t = card_state
                                    .transition_start
                                    .map(|ts| ((now_secs - ts) as f32 / trans_dur).clamp(0.0, 1.0))
                                    .unwrap_or(1.0);
                                if trans_t < 0.999 {
                                    needs_continuous_repaint = true;
                                }
                                let shot_progress = ((now_secs - card_state.last_switch_time) as f32
                                    / self.settings.carousel_interval_secs.max(1.0))
                                    .clamp(0.0, 1.0);
                                let kb_seed = card_state.ken_burns_seed + (cur_idx as f32) * 0.37;
                                let transition_kind = if card_state.hover_shot_index.is_some() {
                                    CarouselTransition::Crossfade
                                } else {
                                    self.settings.carousel_transition
                                };

                                let cur_tex = self.textures.get_or_load(&cur_path).cloned();
                                let prev_tex = prev_path
                                    .as_ref()
                                    .and_then(|p| self.textures.get_or_load(p).cloned());

                                if let Some(cur) = cur_tex {
                                    paint_carousel_image(
                                        ui,
                                        img_rect,
                                        img_cr,
                                        &cur,
                                        prev_tex.as_ref(),
                                        trans_t,
                                        shot_progress,
                                        kb_seed,
                                        transition_kind,
                                        hl,
                                    );
                                    drew_image = true;
                                }
                            }

                            if !drew_image {
                                if let Some(ref cp) = cover_path {
                                    if let Some(tex) = self.textures.get_or_load(cp).cloned() {
                                        let zoom = 1.0 + 0.035 * hl;
                                        paint_cover_cropped(
                                            ui.painter(),
                                            img_rect,
                                            img_cr,
                                            &tex,
                                            zoom,
                                            Vec2::ZERO,
                                            Color32::WHITE,
                                        );
                                        drew_image = true;
                                    }
                                }
                            }

                            if !drew_image {
                                // Clean placeholder while scraping / decoding
                                paint_placeholder(
                                    ui.painter(),
                                    img_rect,
                                    img_cr,
                                    &game.name,
                                    self.scraping_ids.contains(&game.id),
                                    design,
                                );
                            }

                            // On-card title overlay (bottom-left corner, top-center, or bottom-center)
                            if self.settings.show_titles {
                                let display_title = if design.title_upper {
                                    game.name.to_uppercase()
                                } else {
                                    game.name.clone()
                                };
                                let max_chars = ((card_w / 7.4) as usize).max(10);
                                let truncated = truncate_label(&display_title, max_chars);
                                paint_title_overlay(
                                    ui.painter(),
                                    img_rect,
                                    img_cr,
                                    &truncated,
                                    self.settings.title_position,
                                    hl,
                                );
                            }

                            // When title is at Top Center, push top-left / top-right status badges slightly down so they never overlap
                            let badge_top = if self.settings.show_titles
                                && self.settings.title_position == TitlePosition::TopCenter
                            {
                                img_rect.top() + 34.0
                            } else {
                                img_rect.top() + 8.0
                            };

                            // Subtle screenshot count indicator dots (carousel mode OR hover-scrolling screenshots)
                            if let Some(active_i) = active_shot_idx.filter(|_| screenshots.len() > 1)
                            {
                                let count = screenshots.len().min(8);
                                let dot_spacing = 7.5;
                                let total_w = (count as f32 - 1.0) * dot_spacing;
                                let (base_x, dot_y) = if self.settings.show_titles
                                    && self.settings.title_position == TitlePosition::BottomLeft
                                {
                                    // Tuck dots neatly in bottom-right so they never collide with bottom-left title
                                    (img_rect.right() - 12.0 - total_w, img_rect.bottom() - 13.0)
                                } else if self.settings.show_titles
                                    && self.settings.title_position == TitlePosition::BottomCenter
                                {
                                    (img_rect.center().x - total_w * 0.5, img_rect.top() + 12.0)
                                } else {
                                    (img_rect.center().x - total_w * 0.5, img_rect.bottom() - 10.0)
                                };
                                for d_i in 0..count {
                                    let is_act = d_i == (active_i % count);
                                    let c = if is_act {
                                        design.accent
                                    } else {
                                        Color32::from_rgba_unmultiplied(255, 255, 255, 110)
                                    };
                                    ui.painter().circle_filled(
                                        Pos2::new(base_x + d_i as f32 * dot_spacing, dot_y),
                                        if is_act { 2.8 } else { 1.8 },
                                        c,
                                    );
                                }

                                // Show crisp `3 / 8` counter pill when actively hovering / scrolling gameplay images
                                if is_hovered {
                                    let counter = format!("{} / {}", active_i + 1, screenshots.len());
                                    let pill = Rect::from_min_size(
                                        Pos2::new(img_rect.left() + 8.0, badge_top),
                                        Vec2::new(46.0, 20.0),
                                    );
                                    ui.painter().rect_filled(
                                        pill,
                                        CornerRadius::same(6),
                                        Color32::from_black_alpha(185),
                                    );
                                    ui.painter().text(
                                        pill.center(),
                                        egui::Align2::CENTER_CENTER,
                                        counter,
                                        FontId::proportional(10.5),
                                        Color32::WHITE,
                                    );
                                }
                            }

                            // Loading badge while hidden preview window is decoding frame 1
                            let preview_loading_this = self
                                .active_preview
                                .as_ref()
                                .map(|p| p.game_id() == game.id && p.is_loading())
                                .unwrap_or(false);
                            if preview_loading_this {
                                let bar_h = 3.5;
                                let bar_fill = Rect::from_min_max(
                                    Pos2::new(img_rect.left(), img_rect.bottom() - bar_h),
                                    img_rect.max,
                                );
                                ui.painter().rect_filled(bar_fill, 0.0, design.accent);
                                let pill_rect = Rect::from_min_size(
                                    Pos2::new(img_rect.right() - 78.0, badge_top),
                                    Vec2::new(70.0, 20.0),
                                );
                                ui.painter().rect_filled(
                                    pill_rect,
                                    CornerRadius::same(6),
                                    Color32::from_black_alpha(200),
                                );
                                ui.painter().text(
                                    pill_rect.center(),
                                    egui::Align2::CENTER_CENTER,
                                    "Loading...",
                                    FontId::proportional(10.5),
                                    design.accent,
                                );
                            }

                            // Show subtle pause countdown pill while video timer is paused from scrolling
                            if is_hovered {
                                if let Some(rem) = scroll_pause_rem {
                                    let pill_rect = Rect::from_min_size(
                                        Pos2::new(img_rect.right() - 62.0, badge_top),
                                        Vec2::new(54.0, 20.0),
                                    );
                                    ui.painter().rect_filled(
                                        pill_rect,
                                        CornerRadius::same(6),
                                        Color32::from_black_alpha(185),
                                    );
                                    ui.painter().text(
                                        pill_rect.center(),
                                        egui::Align2::CENTER_CENTER,
                                        format!("⏸ {:.1}s", rem),
                                        FontId::proportional(10.5),
                                        design.text_dim,
                                    );
                                }
                            }

                            // 2-second hover video preview charge bar along bottom of image!
                            if hover_progress > 0.01 {
                                let bar_h = 3.5;
                                let bar_bg = Rect::from_min_max(
                                    Pos2::new(img_rect.left(), img_rect.bottom() - bar_h),
                                    img_rect.max,
                                );
                                ui.painter()
                                    .rect_filled(bar_bg, 0.0, Color32::from_black_alpha(140));
                                let bar_fill = Rect::from_min_max(
                                    bar_bg.min,
                                    Pos2::new(
                                        bar_bg.left() + bar_bg.width() * hover_progress,
                                        bar_bg.bottom(),
                                    ),
                                );
                                ui.painter().rect_filled(bar_fill, 0.0, design.accent);

                                // Subtle top-right pill showing video preview charge
                                let remaining =
                                    (self.settings.hover_video_delay_secs * (1.0 - hover_progress))
                                        .max(0.0);
                                let badge_text = if game.best_video_source().is_some() {
                                    format!("▶ {:.1}s", remaining)
                                } else {
                                    format!("🔍 {:.1}s", remaining)
                                };
                                let pill_rect = Rect::from_min_size(
                                    Pos2::new(img_rect.right() - 62.0, badge_top),
                                    Vec2::new(54.0, 20.0),
                                );
                                ui.painter().rect_filled(
                                    pill_rect,
                                    CornerRadius::same(6),
                                    Color32::from_black_alpha(185),
                                );
                                ui.painter().text(
                                    pill_rect.center(),
                                    egui::Align2::CENTER_CENTER,
                                    badge_text,
                                    FontId::proportional(10.5),
                                    design.accent,
                                );
                            }

                            // Scraping spinner badge if active
                            if self.scraping_ids.contains(&game.id) {
                                let pill = Rect::from_min_size(
                                    Pos2::new(img_rect.left() + 8.0, badge_top),
                                    Vec2::new(72.0, 20.0),
                                );
                                ui.painter().rect_filled(
                                    pill,
                                    CornerRadius::same(6),
                                    Color32::from_black_alpha(185),
                                );
                                ui.painter().text(
                                    pill.center(),
                                    egui::Align2::CENTER_CENTER,
                                    "Scraping...",
                                    FontId::proportional(10.5),
                                    design.accent2,
                                );
                            }

                            // Outer border stroke (illuminates with theme accent on hover)
                            let border_color = lerp_color(
                                design.topbar_border,
                                design.accent,
                                hl,
                            );
                            ui.painter().rect_stroke(
                                card_rect,
                                cr,
                                Stroke::new(
                                    design.border_width + 0.8 * hl,
                                    border_color,
                                ),
                                StrokeKind::Inside,
                            );

                            // Double-click launches game if shortcut_path exists
                            if response.double_clicked() && !game.shortcut_path.is_empty() {
                                action_launch = Some(game.shortcut_path.clone());
                            }

                            // Right-click context menu
                            response.context_menu(|ui| {
                                ui.label(RichText::new(&game.name).strong());
                                if !game.year.is_empty() || !game.tag.is_empty() {
                                    let meta = [game.year.as_str(), game.tag.as_str()]
                                        .into_iter()
                                        .filter(|s| !s.is_empty())
                                        .collect::<Vec<_>>()
                                        .join(" · ");
                                    ui.label(RichText::new(meta).size(11.0).color(design.text_dim));
                                }
                                ui.separator();

                                if !game.shortcut_path.is_empty()
                                    && ui.button("▶ Launch Game").clicked()
                                {
                                    action_launch = Some(game.shortcut_path.clone());
                                    ui.close_menu();
                                }
                                if ui.button("🎬 Preview Gameplay Video Now").clicked() {
                                    action_preview_now = Some((game.id.clone(), rect));
                                    ui.close_menu();
                                }
                                if !game.sources.is_empty() {
                                    ui.menu_button("🎞 Select Scraped Trailer", |ui| {
                                        for (s_idx, src) in game.sources.iter().enumerate() {
                                            let is_active = game.trailer_path.is_none()
                                                && game.current_source_index == s_idx;
                                            let lbl = truncate_label(&src.title, 48);
                                            if ui.selectable_label(is_active, lbl).clicked() {
                                                action_select_source = Some((game.id.clone(), s_idx));
                                                ui.close_menu();
                                            }
                                        }
                                    });
                                }
                                if screenshots.len() > 1 && ui.button("⏭ Next Gameplay Image").clicked()
                                {
                                    action_next_shot = Some(game.id.clone());
                                    ui.close_menu();
                                }
                                ui.separator();
                                if ui.button("↻ Re-scrape Cover & Screenshots").clicked() {
                                    action_rescrape = Some(game.id.clone());
                                    ui.close_menu();
                                }
                                if ui.button("🖼 Set Custom Cover Image...").clicked() {
                                    action_custom_cover = Some(game.id.clone());
                                    ui.close_menu();
                                }
                                if ui.button("🔗 Set Custom Video URL / File...").clicked() {
                                    action_custom_video =
                                        Some((game.id.clone(), game.name.clone()));
                                    ui.close_menu();
                                }
                                if !game.shortcut_path.is_empty()
                                    && ui.button("📂 Open Game Location").clicked()
                                {
                                    action_open_folder = Some(game.shortcut_path.clone());
                                    ui.close_menu();
                                }
                                ui.separator();
                                if ui.button("🗑 Remove from Library (keep files)").clicked() {
                                    action_remove = Some((game.id.clone(), false));
                                    ui.close_menu();
                                }
                                if ui
                                    .button(
                                        RichText::new("🗑 Remove & Delete Cached Media")
                                            .color(Color32::from_rgb(245, 110, 110)),
                                    )
                                    .clicked()
                                {
                                    action_remove = Some((game.id.clone(), true));
                                    ui.close_menu();
                                }
                            });

                            if col + 1 < cols {
                                ui.add_space(gap);
                            }
                        }
                    });
                    ui.add_space(gap);
                }
                ui.add_space(pad);
            });

        // Apply deferred context menu actions
        if let Some(path) = action_launch {
            if let Err(e) = open::that(&path) {
                self.set_toast(format!("Could not launch: {e}"));
            }
        }
        if let Some((gid, rect)) = action_preview_now {
            self.open_video_preview_for(ctx, &gid, rect, design);
        }
        if let Some((gid, s_idx)) = action_select_source {
            if let Some(g) = self.games.iter_mut().find(|g| g.id == gid) {
                g.trailer_path = None;
                g.current_source_index = s_idx;
                let title = g
                    .sources
                    .get(s_idx)
                    .map(|s| s.title.clone())
                    .unwrap_or_else(|| "Selected trailer".into());
                save_games(&self.paths, &self.games);
                self.set_toast(format!("Trailer set: {}", truncate_label(&title, 44)));
            }
        }
        if let Some(gid) = action_next_shot {
            if let Some(game) = self.games.iter().find(|g| g.id == gid) {
                let len = game.existing_screenshots().len();
                if len > 1 {
                    if let Some(st) = self.cards.get_mut(&gid) {
                        st.prev_index = Some(st.carousel_index % len);
                        st.carousel_index = (st.carousel_index + 1) % len;
                        st.last_switch_time = now_secs;
                        st.transition_start = Some(now_secs);
                    }
                }
            }
        }
        if let Some(gid) = action_rescrape {
            self.enqueue_scrape(&gid, true);
            self.set_toast("Re-scraping artwork & screenshots...");
        }
        if let Some(gid) = action_custom_cover {
            self.set_custom_cover(&gid);
        }
        if let Some((gid, gname)) = action_custom_video {
            let existing = self
                .games
                .iter()
                .find(|g| g.id == gid)
                .and_then(|g| g.best_video_source())
                .unwrap_or_default();
            self.custom_url_modal = Some(CustomUrlModal {
                game_id: gid,
                game_name: gname,
                url_input: existing,
            });
        }
        if let Some(path_str) = action_open_folder {
            let p = Path::new(&path_str);
            let folder = if p.is_dir() {
                p
            } else {
                p.parent().unwrap_or(p)
            };
            let _ = open::that(folder);
        }
        if let Some((gid, del)) = action_remove {
            self.remove_game(&gid, del);
        }

        // Update 2-second hover timer -> trigger gameplay video preview!
        let in_cooldown = self
            .preview_cooldown_until
            .map(|until| Instant::now() < until)
            .unwrap_or(false);

        if self.active_preview.is_none() && self.fallback_preview.is_none() && !in_cooldown {
            if let Some((gid, card_rect)) = hovered_this_frame {
                // Clear scroll pause if pointer moved to a different card
                if self
                    .scroll_video_pause
                    .as_ref()
                    .map(|(pgid, _)| pgid != &gid)
                    .unwrap_or(false)
                {
                    self.scroll_video_pause = None;
                }

                if scrolled_hovered_card {
                    // Pause the video popup timer for `scroll_pause_video_secs` (default 5s)
                    let pause_secs = self.settings.scroll_pause_video_secs;
                    if pause_secs > 0.05 {
                        self.scroll_video_pause = Some((
                            gid.clone(),
                            Instant::now() + std::time::Duration::from_secs_f32(pause_secs),
                        ));
                    } else {
                        self.scroll_video_pause = None;
                    }
                    self.hover_tracker = Some(HoverTracker {
                        game_id: gid,
                        started_at: Instant::now(),
                        triggered: false,
                    });
                } else {
                    let is_scroll_paused = self
                        .scroll_video_pause
                        .as_ref()
                        .filter(|(pgid, _)| pgid == &gid)
                        .map(|(_, until)| Instant::now() < *until)
                        .unwrap_or(false);

                    if is_scroll_paused {
                        // Keep hover timer reset while paused so the full hover delay starts after pause ends
                        self.hover_tracker = Some(HoverTracker {
                            game_id: gid,
                            started_at: Instant::now(),
                            triggered: false,
                        });
                    } else {
                        self.scroll_video_pause = None;
                        let should_open = match self.hover_tracker.as_mut() {
                            Some(ht) if ht.game_id == gid => {
                                if !ht.triggered
                                    && ht.started_at.elapsed().as_secs_f32()
                                        >= self.settings.hover_video_delay_secs
                                {
                                    ht.triggered = true;
                                    true
                                } else {
                                    false
                                }
                            }
                            _ => {
                                self.hover_tracker = Some(HoverTracker {
                                    game_id: gid.clone(),
                                    started_at: Instant::now(),
                                    triggered: false,
                                });
                                false
                            }
                        };
                        if should_open {
                            self.open_video_preview_for(ctx, &gid, card_rect, design);
                        }
                    }
                }
            } else {
                self.hover_tracker = None;
                self.scroll_video_pause = None;
            }
        }

        if needs_continuous_repaint {
            ctx.request_repaint();
        }
    }

    fn draw_fallback_preview(&mut self, ctx: &egui::Context, design: &Design) {
        let Some(ref fp) = self.fallback_preview else {
            return;
        };
        let preview_rect = Rect::from_center_size(fp.center, fp.size);

        // Close immediately when mouse moves outside the enlarged fallback preview!
        if let Some(pointer) = ctx.pointer_hover_pos() {
            if !preview_rect.expand(14.0).contains(pointer) {
                self.close_preview();
                return;
            }
        }

        let Some(game) = self.games.iter().find(|g| g.id == fp.game_id).cloned() else {
            self.close_preview();
            return;
        };

        let screenshots = game.existing_screenshots();
        let elapsed = fp.opened_at.elapsed().as_secs_f64();
        let img_path = if !screenshots.is_empty() {
            let idx = ((elapsed / 2.2) as usize) % screenshots.len();
            Some(screenshots[idx].clone())
        } else {
            game.existing_cover()
        };

        egui::Area::new(Id::new("motiv_fallback_preview"))
            .fixed_pos(preview_rect.min)
            .order(egui::Order::Foreground)
            .show(ctx, |ui| {
                let (rect, _) = ui.allocate_exact_size(fp.size, Sense::hover());
                let cr = CornerRadius::same(14);
                ui.painter().rect_filled(
                    rect.expand(6.0),
                    CornerRadius::same(18),
                    Color32::from_black_alpha(150),
                );
                ui.painter().rect_filled(rect, cr, design.plate);

                if let Some(ref p) = img_path {
                    if let Some(tex) = self.textures.get_or_load(p).cloned() {
                        paint_cover_cropped(
                            ui.painter(),
                            rect,
                            cr,
                            &tex,
                            1.0,
                            Vec2::ZERO,
                            Color32::WHITE,
                        );
                    }
                }

                // Bottom caption bar
                let bar = Rect::from_min_max(
                    Pos2::new(rect.left(), rect.bottom() - 42.0),
                    rect.max,
                );
                ui.painter().rect_filled(
                    bar,
                    CornerRadius {
                        nw: 0,
                        ne: 0,
                        sw: 14,
                        se: 14,
                    },
                    Color32::from_black_alpha(190),
                );
                ui.painter().text(
                    Pos2::new(bar.left() + 16.0, bar.center().y),
                    egui::Align2::LEFT_CENTER,
                    &game.name,
                    FontId::proportional(15.0),
                    Color32::WHITE,
                );
                ui.painter().text(
                    Pos2::new(bar.right() - 16.0, bar.center().y),
                    egui::Align2::RIGHT_CENTER,
                    "No gameplay video yet · Right-click card to set URL",
                    FontId::proportional(11.0),
                    design.text_dim,
                );

                ui.painter().rect_stroke(
                    rect,
                    cr,
                    Stroke::new(2.0_f32, design.accent),
                    StrokeKind::Inside,
                );
            });

        ctx.request_repaint();
    }

    fn draw_drag_overlay(&self, ctx: &egui::Context, design: &Design) {
        let is_dragging = ctx.input(|i| !i.raw.hovered_files.is_empty());
        if !is_dragging {
            return;
        }
        let screen = ctx.screen_rect();
        let painter = ctx.layer_painter(egui::LayerId::new(
            egui::Order::Foreground,
            Id::new("motiv_drag_overlay"),
        ));
        painter.rect_filled(screen, 0.0, Color32::from_black_alpha(165));
        let box_rect = screen.shrink(32.0);
        painter.rect_stroke(
            box_rect,
            CornerRadius::same(18),
            Stroke::new(2.5_f32, design.accent),
            StrokeKind::Inside,
        );
        painter.text(
            screen.center(),
            egui::Align2::CENTER_CENTER,
            "Drop folders, executables (.exe), or shortcuts (.lnk / .url) to add games",
            FontId::proportional(20.0),
            Color32::WHITE,
        );
    }

    fn draw_toast(&mut self, ctx: &egui::Context, design: &Design) {
        let Some((ref msg, created)) = self.status_toast else {
            return;
        };
        let age = created.elapsed().as_secs_f32();
        if age > 3.6 {
            self.status_toast = None;
            return;
        }
        let alpha = if age > 3.0 {
            ((3.6 - age) / 0.6).clamp(0.0, 1.0)
        } else {
            1.0
        };
        let msg_clone = msg.clone();
        egui::Area::new(Id::new("motiv_toast"))
            .anchor(egui::Align2::CENTER_BOTTOM, Vec2::new(0.0, -22.0))
            .order(egui::Order::Foreground)
            .show(ctx, |ui| {
                egui::Frame::NONE
                    .fill(Color32::from_rgba_unmultiplied(
                        design.plate.r(),
                        design.plate.g(),
                        design.plate.b(),
                        (235.0 * alpha) as u8,
                    ))
                    .stroke(Stroke::new(
                        1.0_f32,
                        design.accent.linear_multiply(0.75 * alpha),
                    ))
                    .corner_radius(CornerRadius::same(10))
                    .inner_margin(egui::Margin::symmetric(16, 9))
                    .show(ui, |ui| {
                        ui.label(
                            RichText::new(msg_clone)
                                .size(12.5)
                                .color(design.text.linear_multiply(alpha)),
                        );
                    });
            });
        ctx.request_repaint();
    }
}

impl eframe::App for MotivApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        let now = Instant::now();
        let dt = now.duration_since(self.last_frame_time).as_secs_f32().clamp(0.001, 0.05);
        self.last_frame_time = now;
        let now_secs = self.start_time.elapsed().as_secs_f64();

        // Poll background workers (scraper + image decoder)
        self.poll_scraper_events();
        self.textures.poll(ctx);

        // If window moved across monitors with different DPIs, close any stale hover preview & refresh
        let cur_ppp = ctx.pixels_per_point();
        if (cur_ppp - self.last_ppp).abs() > 0.01 {
            self.last_ppp = cur_ppp;
            self.close_preview();
            ctx.request_repaint();
        }

        // Monitor active native MPV hover video preview: close the instant mouse leaves!
        if let Some(ref preview) = self.active_preview {
            let minimized = ctx.input(|i| i.viewport().minimized.unwrap_or(false));
            if minimized || !preview.is_cursor_inside() {
                self.close_preview();
            } else {
                // Keep checking cursor position at ~60Hz while preview window is open
                ctx.request_repaint_after(std::time::Duration::from_millis(16));
            }
        }

        self.handle_shortcuts(ctx);
        self.handle_dropped_files(ctx);

        let design = designs::resolve_design(&self.settings.design);
        if self.applied_design_id != design.id {
            designs::apply_egui_visuals(ctx, design);
            self.applied_design_id = design.id.to_string();
        }

        if self.settings.show_topbar {
            self.draw_topbar(ctx, design);
        }

        let mut empty_space_right_clicked = false;
        egui::CentralPanel::default()
            .frame(egui::Frame::NONE)
            .show(ctx, |ui| {
                let full_rect = ui.max_rect();
                self.paint_backdrop(ui, full_rect, design);

                if self.games.is_empty() {
                    self.draw_empty_state(ui, design);
                } else {
                    self.draw_game_grid(ctx, ui, design, dt, now_secs);
                }

                // Right-click on empty background area (not on any game card) toggles the top bar
                if self.custom_url_modal.is_none()
                    && self.add_name_modal.is_none()
                    && self.active_preview.is_none()
                    && self.fallback_preview.is_none()
                {
                    let right_click_pos = ctx.input(|i| {
                        if i.pointer.secondary_clicked() {
                            i.pointer.interact_pos()
                        } else {
                            None
                        }
                    });
                    if let Some(pos) = right_click_pos {
                        if full_rect.contains(pos) {
                            let hit_card = self
                                .cards
                                .values()
                                .any(|c| c.last_rect.map(|r| r.contains(pos)).unwrap_or(false));
                            if !hit_card {
                                empty_space_right_clicked = true;
                            }
                        }
                    }
                }
            });

        if empty_space_right_clicked {
            self.settings.show_topbar = !self.settings.show_topbar;
            if !self.settings.show_topbar {
                self.show_settings_panel = false;
                self.show_carousel_popover = false;
            }
            save_settings(&self.paths, &self.settings);
        }

        if !self.settings.show_topbar {
            self.draw_floating_corner_pill(ctx, design);
        }

        self.draw_carousel_popover(ctx, design);
        self.draw_settings_panel(ctx, design);
        self.draw_fallback_preview(ctx, design);
        self.draw_modals(ctx);
        self.draw_drag_overlay(ctx, design);
        self.draw_toast(ctx, design);
    }

    fn on_exit(&mut self, _gl: Option<&eframe::glow::Context>) {
        self.close_preview();
        save_games(&self.paths, &self.games);
        save_settings(&self.paths, &self.settings);
    }
}

// ============================================================================
// Rendering & math helpers
// ============================================================================

fn ease_in_out_cubic(t: f32) -> f32 {
    let t = t.clamp(0.0, 1.0);
    if t < 0.5 {
        4.0 * t * t * t
    } else {
        1.0 - (-2.0 * t + 2.0).powi(3) * 0.5
    }
}

fn lerp_color(a: Color32, b: Color32, t: f32) -> Color32 {
    let t = t.clamp(0.0, 1.0);
    let mix = |x: u8, y: u8| -> u8 { (x as f32 + (y as f32 - x as f32) * t).round() as u8 };
    Color32::from_rgba_unmultiplied(
        mix(a.r(), b.r()),
        mix(a.g(), b.g()),
        mix(a.b(), b.b()),
        mix(a.a(), b.a()),
    )
}

fn truncate_label(s: &str, max_chars: usize) -> String {
    let count = s.chars().count();
    if count <= max_chars {
        s.to_string()
    } else {
        let mut out: String = s.chars().take(max_chars.saturating_sub(1)).collect();
        out.push('…');
        out
    }
}

/// Aspect-preserving "cover" crop UV rectangle with optional zoom and normalized pan offset.
fn cover_uv(tex: &TextureHandle, dest_rect: Rect, zoom: f32, pan: Vec2) -> Rect {
    let ts = tex.size_vec2();
    if ts.x <= 0.0 || ts.y <= 0.0 || dest_rect.width() <= 0.0 || dest_rect.height() <= 0.0 {
        return Rect::from_min_max(Pos2::ZERO, Pos2::new(1.0, 1.0));
    }
    let tex_aspect = ts.x / ts.y;
    let dst_aspect = dest_rect.width() / dest_rect.height();

    let (mut u_span, mut v_span) = if tex_aspect > dst_aspect {
        (dst_aspect / tex_aspect, 1.0)
    } else {
        (1.0, tex_aspect / dst_aspect)
    };

    let z = zoom.max(1.0);
    u_span /= z;
    v_span /= z;

    let max_pan_u = (1.0 - u_span) * 0.5;
    let max_pan_v = (1.0 - v_span) * 0.5;
    let cu = 0.5 + (pan.x * max_pan_u).clamp(-max_pan_u, max_pan_u);
    let cv = 0.5 + (pan.y * max_pan_v).clamp(-max_pan_v, max_pan_v);

    Rect::from_min_max(
        Pos2::new(cu - u_span * 0.5, cv - v_span * 0.5),
        Pos2::new(cu + u_span * 0.5, cv + v_span * 0.5),
    )
}

fn paint_cover_cropped(
    painter: &egui::Painter,
    rect: Rect,
    rounding: CornerRadius,
    tex: &TextureHandle,
    zoom: f32,
    pan: Vec2,
    tint: Color32,
) {
    let uv = cover_uv(tex, rect, zoom, pan);
    let shape = egui::epaint::RectShape::filled(rect, rounding, tint).with_texture(tex.id(), uv);
    painter.add(egui::Shape::Rect(shape));
}

#[allow(clippy::too_many_arguments)]
fn paint_carousel_image(
    ui: &Ui,
    rect: Rect,
    rounding: CornerRadius,
    cur_tex: &TextureHandle,
    prev_tex: Option<&TextureHandle>,
    trans_t: f32,
    shot_progress: f32,
    kb_seed: f32,
    transition: CarouselTransition,
    hover_level: f32,
) {
    let painter = ui.painter();
    let e = ease_in_out_cubic(trans_t);
    let hover_zoom = 1.0 + 0.03 * hover_level;

    match transition {
        CarouselTransition::Crossfade => {
            if let Some(prev) = prev_tex.filter(|_| trans_t < 0.999) {
                paint_cover_cropped(painter, rect, rounding, prev, hover_zoom, Vec2::ZERO, Color32::WHITE);
                let alpha = (e * 255.0).round() as u8;
                paint_cover_cropped(
                    painter,
                    rect,
                    rounding,
                    cur_tex,
                    hover_zoom,
                    Vec2::ZERO,
                    Color32::from_rgba_unmultiplied(255, 255, 255, alpha),
                );
            } else {
                paint_cover_cropped(painter, rect, rounding, cur_tex, hover_zoom, Vec2::ZERO, Color32::WHITE);
            }
        }
        CarouselTransition::ZoomFade => {
            if let Some(prev) = prev_tex.filter(|_| trans_t < 0.999) {
                paint_cover_cropped(
                    painter,
                    rect,
                    rounding,
                    prev,
                    hover_zoom + 0.08 * e,
                    Vec2::ZERO,
                    Color32::WHITE,
                );
                let alpha = (e * 255.0).round() as u8;
                let in_zoom = hover_zoom + 0.12 * (1.0 - e);
                paint_cover_cropped(
                    painter,
                    rect,
                    rounding,
                    cur_tex,
                    in_zoom,
                    Vec2::ZERO,
                    Color32::from_rgba_unmultiplied(255, 255, 255, alpha),
                );
            } else {
                paint_cover_cropped(painter, rect, rounding, cur_tex, hover_zoom, Vec2::ZERO, Color32::WHITE);
            }
        }
        CarouselTransition::KenBurns => {
            // Smooth cinematic slow pan & zoom across each gameplay image
            let dir_x = if (kb_seed * 10.0) as i32 % 2 == 0 { 1.0 } else { -1.0 };
            let dir_y = if (kb_seed * 23.0) as i32 % 2 == 0 { 0.6 } else { -0.6 };
            let kb_zoom = hover_zoom + 0.04 + 0.10 * shot_progress;
            let kb_pan = Vec2::new(
                dir_x * (-0.55 + 1.1 * shot_progress),
                dir_y * (-0.4 + 0.8 * shot_progress),
            );
            if let Some(prev) = prev_tex.filter(|_| trans_t < 0.999) {
                paint_cover_cropped(
                    painter,
                    rect,
                    rounding,
                    prev,
                    hover_zoom + 0.14,
                    Vec2::new(-dir_x * 0.5, -dir_y * 0.35),
                    Color32::WHITE,
                );
                let alpha = (e * 255.0).round() as u8;
                paint_cover_cropped(
                    painter,
                    rect,
                    rounding,
                    cur_tex,
                    kb_zoom,
                    kb_pan,
                    Color32::from_rgba_unmultiplied(255, 255, 255, alpha),
                );
            } else {
                paint_cover_cropped(painter, rect, rounding, cur_tex, kb_zoom, kb_pan, Color32::WHITE);
            }
        }
        CarouselTransition::SlideLeft => {
            if let Some(prev) = prev_tex.filter(|_| trans_t < 0.999) {
                let clipped = painter.with_clip_rect(rect);
                let w = rect.width();
                let prev_rect = rect.translate(Vec2::new(-w * e, 0.0));
                let cur_rect = rect.translate(Vec2::new(w * (1.0 - e), 0.0));
                paint_cover_cropped(&clipped, prev_rect, rounding, prev, hover_zoom, Vec2::ZERO, Color32::WHITE);
                paint_cover_cropped(&clipped, cur_rect, rounding, cur_tex, hover_zoom, Vec2::ZERO, Color32::WHITE);
            } else {
                paint_cover_cropped(painter, rect, rounding, cur_tex, hover_zoom, Vec2::ZERO, Color32::WHITE);
            }
        }
        CarouselTransition::Wipe => {
            if let Some(prev) = prev_tex.filter(|_| trans_t < 0.999) {
                paint_cover_cropped(painter, rect, rounding, prev, hover_zoom, Vec2::ZERO, Color32::WHITE);
                let reveal_w = rect.width() * e;
                let clip_rect = Rect::from_min_size(rect.min, Vec2::new(reveal_w, rect.height()));
                let clipped = painter.with_clip_rect(clip_rect);
                paint_cover_cropped(&clipped, rect, rounding, cur_tex, hover_zoom, Vec2::ZERO, Color32::WHITE);
            } else {
                paint_cover_cropped(painter, rect, rounding, cur_tex, hover_zoom, Vec2::ZERO, Color32::WHITE);
            }
        }
    }
}

fn paint_title_overlay(
    painter: &egui::Painter,
    rect: Rect,
    rounding: CornerRadius,
    title: &str,
    pos: TitlePosition,
    hover_level: f32,
) {
    let font = FontId::proportional(13.0);
    let scrim_h = (rect.height() * 0.28).clamp(38.0, 62.0);
    let steps = 8usize;
    let max_alpha = 185.0 + 30.0 * hover_level;

    match pos {
        TitlePosition::BottomLeft | TitlePosition::BottomCenter => {
            let clipped = painter.with_clip_rect(rect);
            let step_h = scrim_h / steps as f32;
            for i in 0..steps {
                let t = (i + 1) as f32 / steps as f32;
                let a = (t * t * max_alpha).round() as u8;
                let y0 = rect.bottom() - scrim_h + i as f32 * step_h;
                let band = Rect::from_min_max(
                    Pos2::new(rect.left(), y0),
                    Pos2::new(rect.right(), y0 + step_h + 0.6),
                );
                let cr = if i + 1 == steps {
                    CornerRadius {
                        nw: 0,
                        ne: 0,
                        sw: rounding.sw,
                        se: rounding.se,
                    }
                } else {
                    CornerRadius::ZERO
                };
                clipped.rect_filled(band, cr, Color32::from_black_alpha(a));
            }
            let (anchor, align) = if pos == TitlePosition::BottomLeft {
                (
                    Pos2::new(rect.left() + 10.0, rect.bottom() - 12.0),
                    egui::Align2::LEFT_BOTTOM,
                )
            } else {
                (
                    Pos2::new(rect.center().x, rect.bottom() - 12.0),
                    egui::Align2::CENTER_BOTTOM,
                )
            };
            // Subtle drop shadow + crisp white title
            painter.text(
                anchor + Vec2::new(0.0, 1.2),
                align,
                title,
                font.clone(),
                Color32::from_black_alpha(220),
            );
            painter.text(anchor, align, title, font, Color32::from_rgb(248, 250, 255));
        }
        TitlePosition::TopCenter => {
            let clipped = painter.with_clip_rect(rect);
            let step_h = scrim_h / steps as f32;
            for i in 0..steps {
                let t = 1.0 - (i as f32 / steps as f32);
                let a = (t * t * max_alpha).round() as u8;
                let y0 = rect.top() + i as f32 * step_h;
                let band = Rect::from_min_max(
                    Pos2::new(rect.left(), y0),
                    Pos2::new(rect.right(), y0 + step_h + 0.6),
                );
                let cr = if i == 0 {
                    CornerRadius {
                        nw: rounding.nw,
                        ne: rounding.ne,
                        sw: 0,
                        se: 0,
                    }
                } else {
                    CornerRadius::ZERO
                };
                clipped.rect_filled(band, cr, Color32::from_black_alpha(a));
            }
            let anchor = Pos2::new(rect.center().x, rect.top() + 9.0);
            painter.text(
                anchor + Vec2::new(0.0, 1.2),
                egui::Align2::CENTER_TOP,
                title,
                font.clone(),
                Color32::from_black_alpha(220),
            );
            painter.text(
                anchor,
                egui::Align2::CENTER_TOP,
                title,
                font,
                Color32::from_rgb(248, 250, 255),
            );
        }
    }
}

fn paint_placeholder(
    painter: &egui::Painter,
    rect: Rect,
    rounding: CornerRadius,
    name: &str,
    is_scraping: bool,
    design: &Design,
) {
    painter.rect_filled(rect, rounding, design.plate);
    // Subtle decorative initials
    let initials: String = name
        .split_whitespace()
        .filter_map(|w| w.chars().next())
        .take(3)
        .collect::<String>()
        .to_uppercase();
    painter.text(
        rect.center() - Vec2::new(0.0, 10.0),
        egui::Align2::CENTER_CENTER,
        if initials.is_empty() { "?" } else { &initials },
        FontId::proportional(28.0),
        design.accent.linear_multiply(0.55),
    );
    painter.text(
        rect.center() + Vec2::new(0.0, 20.0),
        egui::Align2::CENTER_CENTER,
        if is_scraping {
            "Fetching cover..."
        } else {
            "No cover yet"
        },
        FontId::proportional(11.5),
        design.text_dim,
    );
}

/// Convert an `egui` logical UI rect into physical desktop screen coordinates for Win32 popup placement.
/// Uses Win32 `ClientToScreen` directly so multi-monitor setups with mixed DPIs and negative coordinates are exact.
fn ui_rect_to_screen_rect(
    ctx: &egui::Context,
    main_hwnd: isize,
    ui_rect: Rect,
) -> Option<ScreenRect> {
    let ppp = ctx.pixels_per_point();
    if let Some((ox, oy)) = dpi_fix::client_origin_screen(main_hwnd) {
        let left = ox + (ui_rect.min.x * ppp).round() as i32;
        let top = oy + (ui_rect.min.y * ppp).round() as i32;
        let right = ox + (ui_rect.max.x * ppp).round() as i32;
        let bottom = oy + (ui_rect.max.y * ppp).round() as i32;
        return Some(ScreenRect {
            left,
            top,
            right,
            bottom,
        });
    }
    let inner = ctx.input(|i| i.viewport().inner_rect)?;
    let left = ((inner.min.x + ui_rect.min.x) * ppp).round() as i32;
    let top = ((inner.min.y + ui_rect.min.y) * ppp).round() as i32;
    let right = ((inner.min.x + ui_rect.max.x) * ppp).round() as i32;
    let bottom = ((inner.min.y + ui_rect.max.y) * ppp).round() as i32;
    Some(ScreenRect {
        left,
        top,
        right,
        bottom,
    })
}
