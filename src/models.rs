use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};

pub const VIDEO_EXTS: &[&str] = &["mp4", "webm", "mkv"];

#[derive(Debug, Clone)]
pub struct AppPaths {
    pub root: PathBuf,
    pub covers_dir: PathBuf,
    pub screenshots_dir: PathBuf,
    pub trailers_dir: PathBuf,
    pub games_json: PathBuf,
    pub settings_json: PathBuf,
}

impl AppPaths {
    pub fn detect() -> Self {
        let exe_dir = std::env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(|d| d.to_path_buf()))
            .unwrap_or_else(|| PathBuf::from("."));

        let cwd = std::env::current_dir().unwrap_or_else(|_| exe_dir.clone());

        // Prefer CWD if running from `cargo run` in the workspace where games.json / mpv.exe live.
        let root = if cwd.join("games.json").exists()
            || cwd.join("mpv.exe").exists()
            || cwd.join("trailers").exists()
        {
            cwd
        } else if exe_dir.join("games.json").exists() || exe_dir.join("mpv.exe").exists() {
            exe_dir
        } else {
            cwd
        };

        let paths = Self {
            covers_dir: root.join("covers"),
            screenshots_dir: root.join("screenshots"),
            trailers_dir: root.join("trailers"),
            games_json: root.join("games.json"),
            settings_json: root.join("settings.json"),
            root,
        };
        paths.ensure_dirs();
        paths
    }

    pub fn ensure_dirs(&self) {
        let _ = fs::create_dir_all(&self.covers_dir);
        let _ = fs::create_dir_all(&self.screenshots_dir);
        let _ = fs::create_dir_all(&self.trailers_dir);
    }

    pub fn find_trailer_file(&self, game_id: &str, source_index: usize) -> Option<PathBuf> {
        let stem = format!("{}_src{}", game_id, source_index);
        for ext in VIDEO_EXTS {
            let cand = self.trailers_dir.join(format!("{}.{}", stem, ext));
            if cand.is_file() {
                return Some(cand);
            }
        }
        None
    }

    pub fn find_mpv(&self) -> Option<PathBuf> {
        let candidates = [
            self.root.join("mpv.exe"),
            self.root.join("mpv.com"),
        ];
        for cand in candidates {
            if cand.is_file() {
                return Some(cand);
            }
        }
        if let Ok(exe) = std::env::current_exe() {
            if let Some(dir) = exe.parent() {
                for name in ["mpv.exe", "mpv.com"] {
                    let cand = dir.join(name);
                    if cand.is_file() {
                        return Some(cand);
                    }
                }
            }
        }
        // Check PATH
        if let Ok(path_var) = std::env::var("PATH") {
            for dir in std::env::split_paths(&path_var) {
                for name in ["mpv.exe", "mpv.com", "mpv"] {
                    let cand = dir.join(name);
                    if cand.is_file() {
                        return Some(cand);
                    }
                }
            }
        }
        None
    }

    pub fn find_ytdlp(&self) -> Option<PathBuf> {
        let cand = self.root.join("yt-dlp.exe");
        if cand.is_file() {
            return Some(cand);
        }
        if let Ok(exe) = std::env::current_exe() {
            if let Some(dir) = exe.parent() {
                let c = dir.join("yt-dlp.exe");
                if c.is_file() {
                    return Some(c);
                }
            }
        }
        if let Ok(path_var) = std::env::var("PATH") {
            for dir in std::env::split_paths(&path_var) {
                for name in ["yt-dlp.exe", "yt-dlp"] {
                    let c = dir.join(name);
                    if c.is_file() {
                        return Some(c);
                    }
                }
            }
        }
        None
    }

    pub fn game_screenshots_dir(&self, game_id: &str) -> PathBuf {
        self.screenshots_dir.join(game_id)
    }

    pub fn cover_path_for(&self, game_id: &str, ext: &str) -> PathBuf {
        self.covers_dir.join(format!("{}.{}", game_id, ext))
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct TrailerSource {
    #[serde(default)]
    pub url: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub downloaded: bool,
    #[serde(default)]
    pub local_path: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Game {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub shortcut_path: String,
    #[serde(default)]
    pub sources: Vec<TrailerSource>,
    #[serde(default)]
    pub current_source_index: usize,
    #[serde(default)]
    pub trailer_path: Option<String>,
    #[serde(default)]
    pub thumbnail_path: Option<String>,
    #[serde(default)]
    pub subtitle: String,
    #[serde(default)]
    pub year: String,
    #[serde(default)]
    pub tag: String,
    #[serde(default)]
    pub accent: String,

    // New Motiv2 Rust fields (backward-compatible with Python games.json)
    #[serde(default)]
    pub steam_app_id: Option<u32>,
    #[serde(default)]
    pub cover_path: Option<String>,
    #[serde(default)]
    pub screenshots: Vec<String>,
    #[serde(default)]
    pub video_urls: Vec<String>,
    #[serde(default)]
    pub metadata_scraped: bool,
}

impl Game {
    pub fn new(id: String, name: String, shortcut_path: String, steam_app_id: Option<u32>) -> Self {
        Self {
            id,
            name,
            shortcut_path,
            sources: Vec::new(),
            current_source_index: 0,
            trailer_path: None,
            thumbnail_path: None,
            subtitle: String::new(),
            year: String::new(),
            tag: String::new(),
            accent: String::new(),
            steam_app_id,
            cover_path: None,
            screenshots: Vec::new(),
            video_urls: Vec::new(),
            metadata_scraped: false,
        }
    }

    pub fn existing_cover(&self) -> Option<PathBuf> {
        self.cover_path
            .as_deref()
            .map(PathBuf::from)
            .filter(|p| p.is_file())
            .or_else(|| {
                self.thumbnail_path
                    .as_deref()
                    .map(PathBuf::from)
                    .filter(|p| p.is_file())
            })
    }

    pub fn existing_screenshots(&self) -> Vec<PathBuf> {
        self.screenshots
            .iter()
            .map(PathBuf::from)
            .filter(|p| p.is_file())
            .collect()
    }

    /// Best playable video source: explicit local trailer first, then selected scraped source, then video_urls.
    pub fn best_video_source(&self) -> Option<String> {
        if let Some(ref p) = self.trailer_path {
            if !p.is_empty() && Path::new(p).is_file() {
                return Some(p.clone());
            }
        }
        if let Some(src) = self.sources.get(self.current_source_index) {
            if let Some(ref lp) = src.local_path {
                if Path::new(lp).is_file() {
                    return Some(lp.clone());
                }
            }
            if !src.url.is_empty() {
                return Some(src.url.clone());
            }
        }
        for url in &self.video_urls {
            if !url.is_empty() {
                return Some(url.clone());
            }
        }
        for src in &self.sources {
            if !src.url.is_empty() {
                return Some(src.url.clone());
            }
        }
        None
    }

    pub fn best_video_label(&self) -> Option<String> {
        if let Some(ref p) = self.trailer_path {
            if !p.is_empty() && Path::new(p).is_file() {
                return Some(format!("{} (Local Trailer)", self.name));
            }
        }
        if let Some(src) = self.sources.get(self.current_source_index) {
            if !src.title.is_empty() {
                return Some(src.title.clone());
            }
        }
        None
    }

    pub fn needs_scrape(&self) -> bool {
        !self.metadata_scraped
            || self.existing_cover().is_none()
            || self.existing_screenshots().is_empty()
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DisplayMode {
    Covers,
    Carousel,
}

impl Default for DisplayMode {
    fn default() -> Self {
        Self::Covers
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CarouselTransition {
    Crossfade,
    ZoomFade,
    KenBurns,
    SlideLeft,
    Wipe,
}

impl Default for CarouselTransition {
    fn default() -> Self {
        Self::Crossfade
    }
}

impl CarouselTransition {
    pub const ALL: &'static [Self] = &[
        Self::Crossfade,
        Self::ZoomFade,
        Self::KenBurns,
        Self::SlideLeft,
        Self::Wipe,
    ];

    pub fn label(self) -> &'static str {
        match self {
            Self::Crossfade => "Crossfade",
            Self::ZoomFade => "Zoom Fade",
            Self::KenBurns => "Ken Burns",
            Self::SlideLeft => "Slide",
            Self::Wipe => "Curtain Wipe",
        }
    }

    pub fn next(self) -> Self {
        let idx = Self::ALL.iter().position(|&t| t == self).unwrap_or(0);
        Self::ALL[(idx + 1) % Self::ALL.len()]
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CardAspect {
    Auto,
    Portrait,
    Landscape,
}

impl Default for CardAspect {
    fn default() -> Self {
        Self::Auto
    }
}

impl CardAspect {
    pub const ALL: &'static [Self] = &[Self::Auto, Self::Portrait, Self::Landscape];

    pub fn label(self) -> &'static str {
        match self {
            Self::Auto => "Auto",
            Self::Portrait => "Portrait (2:3)",
            Self::Landscape => "Widescreen (16:9)",
        }
    }

    /// Returns height / width ratio.
    pub fn ratio_h_over_w(self, mode: DisplayMode) -> f32 {
        match self {
            Self::Auto => match mode {
                DisplayMode::Covers => 1.5,          // 2:3 vertical game cover
                DisplayMode::Carousel => 9.0 / 16.0, // 16:9 widescreen gameplay wallpaper
            },
            Self::Portrait => 1.5,
            Self::Landscape => 9.0 / 16.0,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TitlePosition {
    BottomLeft,
    TopCenter,
    BottomCenter,
}

impl Default for TitlePosition {
    fn default() -> Self {
        Self::BottomLeft
    }
}

impl TitlePosition {
    pub const ALL: &'static [Self] = &[Self::BottomLeft, Self::TopCenter, Self::BottomCenter];

    pub fn label(self) -> &'static str {
        match self {
            Self::BottomLeft => "Bottom Left",
            Self::TopCenter => "Top Center",
            Self::BottomCenter => "Bottom Center",
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct AppSettings {
    pub resolution: String,
    pub theme: String,
    pub design: String,
    pub tilt_mode: String,
    pub ambient: bool,
    pub show_topbar: bool,

    // New Motiv2 Rust settings
    pub display_mode: DisplayMode,
    pub carousel_interval_secs: f32,
    pub carousel_transition: CarouselTransition,
    pub carousel_stagger: bool,
    pub card_aspect: CardAspect,
    pub card_scale: f32,
    pub card_gap: f32,
    pub grid_padding: f32,
    pub hover_video_delay_secs: f32,
    pub scroll_pause_video_secs: f32,
    pub video_start_percent: f32,
    pub hover_video_muted: bool,
    pub show_titles: bool,
    pub title_position: TitlePosition,
    pub proxy_url: String,
}

impl Default for AppSettings {
    fn default() -> Self {
        Self {
            resolution: "720p".into(),
            theme: "midnight".into(),
            design: "obsidian".into(),
            tilt_mode: "shader".into(),
            ambient: true,
            show_topbar: false,
            display_mode: DisplayMode::Covers,
            carousel_interval_secs: 5.0,
            carousel_transition: CarouselTransition::Crossfade,
            carousel_stagger: true,
            card_aspect: CardAspect::Auto,
            card_scale: 1.0,
            card_gap: 16.0,
            grid_padding: 18.0,
            hover_video_delay_secs: 2.0,
            scroll_pause_video_secs: 5.0,
            video_start_percent: 15.0,
            hover_video_muted: true,
            show_titles: true,
            title_position: TitlePosition::BottomLeft,
            proxy_url: String::new(),
        }
    }
}

fn atomic_write_json<T: Serialize>(path: &Path, value: &T) -> std::io::Result<()> {
    let tmp = path.with_extension("json.tmp");
    let data = serde_json::to_string_pretty(value)
        .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))?;
    fs::write(&tmp, data)?;
    fs::rename(&tmp, path)?;
    Ok(())
}

pub fn load_settings(paths: &AppPaths) -> AppSettings {
    let Ok(text) = fs::read_to_string(&paths.settings_json) else {
        return AppSettings::default();
    };
    let clean = text.trim_start_matches('\u{feff}');
    let mut s: AppSettings = serde_json::from_str(clean).unwrap_or_default();
    s.carousel_interval_secs = s.carousel_interval_secs.clamp(1.5, 60.0);
    s.card_scale = s.card_scale.clamp(0.5, 2.0);
    s.card_gap = s.card_gap.clamp(0.0, 48.0);
    s.grid_padding = s.grid_padding.clamp(0.0, 64.0);
    s.hover_video_delay_secs = s.hover_video_delay_secs.clamp(0.2, 5.0);
    s.scroll_pause_video_secs = s.scroll_pause_video_secs.clamp(0.0, 30.0);
    s.video_start_percent = s.video_start_percent.clamp(0.0, 80.0);
    s
}

pub fn save_settings(paths: &AppPaths, settings: &AppSettings) {
    if let Err(e) = atomic_write_json(&paths.settings_json, settings) {
        eprintln!("Failed to save settings.json: {e}");
    }
}

pub fn load_games(paths: &AppPaths) -> Vec<Game> {
    let Ok(text) = fs::read_to_string(&paths.games_json) else {
        return Vec::new();
    };
    let clean = text.trim_start_matches('\u{feff}');
    let Ok(val) = serde_json::from_str::<serde_json::Value>(clean) else {
        return Vec::new();
    };
    let Some(obj) = val.as_object() else {
        return Vec::new();
    };

    let mut games = Vec::new();
    for (key, entry) in obj {
        match serde_json::from_value::<Game>(entry.clone()) {
            Ok(mut game) => {
                if game.id.is_empty() {
                    game.id = key.clone();
                }
                // Repair local trailer path ONLY if already scraped and no online gameplay trailers exist
                let has_online_videos = !game.video_urls.is_empty()
                    || game.sources.iter().any(|s| !s.url.is_empty());
                let trailer_missing = game
                    .trailer_path
                    .as_deref()
                    .map(|p| !Path::new(p).is_file())
                    .unwrap_or(true);
                if game.metadata_scraped && trailer_missing && !has_online_videos {
                    if let Some(found) = paths.find_trailer_file(&game.id, game.current_source_index) {
                        game.trailer_path = Some(found.to_string_lossy().into_owned());
                    }
                }
                // Discover cached cover if cover_path unset
                if game.existing_cover().is_none() {
                    for ext in ["jpg", "png", "webp"] {
                        let cand = paths.cover_path_for(&game.id, ext);
                        if cand.is_file() {
                            game.cover_path = Some(cand.to_string_lossy().into_owned());
                            break;
                        }
                    }
                }
                // Discover cached screenshots if list empty
                if game.existing_screenshots().is_empty() {
                    let sdir = paths.game_screenshots_dir(&game.id);
                    if let Ok(rd) = fs::read_dir(&sdir) {
                        let mut found: Vec<PathBuf> = rd
                            .flatten()
                            .map(|e| e.path())
                            .filter(|p| p.is_file())
                            .collect();
                        found.sort();
                        if !found.is_empty() {
                            game.screenshots = found
                                .into_iter()
                                .map(|p| p.to_string_lossy().into_owned())
                                .collect();
                        }
                    }
                }
                games.push(game);
            }
            Err(e) => {
                eprintln!("Skipping invalid game entry '{}': {}", key, e);
            }
        }
    }
    games
}

pub fn save_games(paths: &AppPaths, games: &[Game]) {
    // Preserve compatibility with Motiv2's `{ "<id>": { ... } }` format.
    let mut map: HashMap<String, &Game> = HashMap::with_capacity(games.len());
    // Use serde_json::Map so insertion order is preserved!
    let mut ordered = serde_json::Map::with_capacity(games.len());
    for g in games {
        map.insert(g.id.clone(), g);
        if let Ok(v) = serde_json::to_value(g) {
            ordered.insert(g.id.clone(), v);
        }
    }
    let _ = map;
    if let Err(e) = atomic_write_json(&paths.games_json, &ordered) {
        eprintln!("Failed to save games.json: {e}");
    }
}
