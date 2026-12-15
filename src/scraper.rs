use crate::models::AppPaths;
use image::ImageFormat;
use reqwest::blocking::Client;
use serde::Deserialize;
use std::fs;
use std::io::Cursor;
use std::path::{Path, PathBuf};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

const MAX_SCREENSHOTS: usize = 8;
const MAX_SCREENSHOT_WIDTH: u32 = 1280;
const WORKER_COUNT: usize = 3;

#[derive(Debug, Clone)]
pub struct ScrapeJob {
    pub game_id: String,
    pub game_name: String,
    pub steam_app_id: Option<u32>,
    pub force: bool,
    pub proxy_url: String,
}

#[derive(Debug, Clone)]
pub struct ScrapedVideo {
    pub title: String,
    pub url: String,
}

#[derive(Debug, Clone)]
pub enum ScrapeEvent {
    Started {
        game_id: String,
    },
    CoverReady {
        game_id: String,
        cover_path: PathBuf,
        steam_app_id: Option<u32>,
    },
    ScreenshotReady {
        game_id: String,
        screenshot_path: PathBuf,
    },
    Finished {
        game_id: String,
        steam_app_id: Option<u32>,
        cover_path: Option<PathBuf>,
        screenshots: Vec<PathBuf>,
        videos: Vec<ScrapedVideo>,
        year: Option<String>,
        tag: Option<String>,
    },
    Error {
        game_id: String,
        message: String,
    },
}

pub struct ScraperPool {
    job_tx: Sender<ScrapeJob>,
    event_rx: Receiver<ScrapeEvent>,
}

impl ScraperPool {
    pub fn new(paths: AppPaths, repaint_ctx: egui::Context) -> Self {
        let (job_tx, job_rx) = mpsc::channel::<ScrapeJob>();
        let (event_tx, event_rx) = mpsc::channel::<ScrapeEvent>();
        let shared_rx = Arc::new(Mutex::new(job_rx));

        for idx in 0..WORKER_COUNT {
            let rx = Arc::clone(&shared_rx);
            let tx = event_tx.clone();
            let paths = paths.clone();
            let ctx = repaint_ctx.clone();
            let _ = thread::Builder::new()
                .name(format!("motiv-scraper-{idx}"))
                .spawn(move || loop {
                    let job = {
                        let guard = match rx.lock() {
                            Ok(g) => g,
                            Err(_) => return,
                        };
                        match guard.recv() {
                            Ok(j) => j,
                            Err(_) => return,
                        }
                    };
                    let _ = tx.send(ScrapeEvent::Started {
                        game_id: job.game_id.clone(),
                    });
                    ctx.request_repaint();

                    match run_scrape_job(&paths, &job, &tx, &ctx) {
                        Ok(res) => {
                            let _ = tx.send(res);
                        }
                        Err(e) => {
                            let _ = tx.send(ScrapeEvent::Error {
                                game_id: job.game_id.clone(),
                                message: e,
                            });
                        }
                    }
                    ctx.request_repaint();
                });
        }

        Self { job_tx, event_rx }
    }

    pub fn enqueue(&self, job: ScrapeJob) {
        let _ = self.job_tx.send(job);
    }

    pub fn drain_events(&self) -> Vec<ScrapeEvent> {
        let mut out = Vec::new();
        while let Ok(ev) = self.event_rx.try_recv() {
            out.push(ev);
        }
        out
    }
}

fn build_client(proxy_url: &str) -> Result<Client, String> {
    let mut builder = Client::builder()
        .user_agent("Motiv/2.0 (Game Library Showcase; desktop app)")
        .timeout(Duration::from_secs(20))
        .connect_timeout(Duration::from_secs(10));

    let trimmed = proxy_url.trim();
    if !trimmed.is_empty() {
        let proxy = reqwest::Proxy::all(trimmed).map_err(|e| format!("Invalid proxy URL: {e}"))?;
        builder = builder.proxy(proxy);
    }

    builder
        .build()
        .map_err(|e| format!("HTTP client error: {e}"))
}

// ============================================================================
// Smart Game Name Expansion & Fuzzy Scoring (Cod MW2, GTA 6, Hades 1, etc.)
// ============================================================================

fn expand_token(tok: &str, is_first: bool, word_count: usize) -> Option<&'static str> {
    match tok {
        "cod" => Some("Call of Duty"),
        "mw" => Some("Modern Warfare"),
        "mw2" => Some("Modern Warfare II"),
        "mw3" => Some("Modern Warfare III"),
        "bo" => Some("Black Ops"),
        "bo2" => Some("Black Ops II"),
        "bo3" => Some("Black Ops III"),
        "bo4" => Some("Black Ops 4"),
        "bo6" => Some("Black Ops 6"),
        "gta" => Some("Grand Theft Auto"),
        "rdr" => Some("Red Dead Redemption"),
        "rdr2" => Some("Red Dead Redemption 2"),
        "gow" => Some("God of War"),
        "tlou" => Some("The Last of Us"),
        "tlou2" => Some("The Last of Us Part II"),
        "nfs" => Some("Need for Speed"),
        "csgo" => Some("Counter-Strike Global Offensive"),
        "cs2" => Some("Counter-Strike 2"),
        "lol" => Some("League of Legends"),
        "wow" => Some("World of Warcraft"),
        "re2" => Some("Resident Evil 2"),
        "re3" => Some("Resident Evil 3"),
        "re4" => Some("Resident Evil 4"),
        "re7" => Some("Resident Evil 7"),
        "re8" => Some("Resident Evil Village"),
        "ff7" => Some("Final Fantasy VII"),
        "ff14" => Some("Final Fantasy XIV"),
        "ff16" => Some("Final Fantasy XVI"),
        "mk1" => Some("Mortal Kombat 1"),
        "mk8" => Some("Mario Kart 8 Deluxe"),
        "mk11" => Some("Mortal Kombat 11"),
        "fh4" => Some("Forza Horizon 4"),
        "fh5" => Some("Forza Horizon 5"),
        "gt7" => Some("Gran Turismo 7"),
        "sm64" => Some("Super Mario 64"),
        "smo" => Some("Super Mario Odyssey"),
        "ssbu" => Some("Super Smash Bros Ultimate"),
        "botw" => Some("The Legend of Zelda Breath of the Wild"),
        "totk" => Some("The Legend of Zelda Tears of the Kingdom"),
        "oot" => Some("The Legend of Zelda Ocarina of Time"),
        "pkmn" => Some("Pokemon"),
        "mgs" => Some("Metal Gear Solid"),
        "mgs3" => Some("Metal Gear Solid 3"),
        "ac" if is_first && word_count >= 2 => Some("Assassin's Creed"),
        "bf" if is_first && word_count >= 2 => Some("Battlefield"),
        "bf1" => Some("Battlefield 1"),
        "bf4" => Some("Battlefield 4"),
        "bf5" | "bfv" => Some("Battlefield V"),
        "mc" if word_count == 1 => Some("Minecraft"),
        _ => None,
    }
}

fn arabic_to_roman_token(tok: &str) -> Option<&'static str> {
    match tok {
        "2" => Some("II"),
        "3" => Some("III"),
        "4" => Some("IV"),
        "5" => Some("V"),
        "6" => Some("VI"),
        "7" => Some("VII"),
        _ => None,
    }
}

fn roman_to_arabic_token(tok: &str) -> Option<&'static str> {
    match tok.to_ascii_lowercase().as_str() {
        "ii" => Some("2"),
        "iii" => Some("3"),
        "iv" => Some("4"),
        "v" => Some("5"),
        "vi" => Some("6"),
        "vii" => Some("7"),
        _ => None,
    }
}

/// Build an ordered list of normalized/expanded search queries for a user's game name.
pub fn build_search_queries(raw_name: &str) -> Vec<String> {
    let mut queries: Vec<String> = Vec::new();
    let mut push_unique = |q: String| {
        let trimmed = q.split_whitespace().collect::<Vec<_>>().join(" ");
        if !trimmed.is_empty()
            && !queries
                .iter()
                .any(|existing| existing.eq_ignore_ascii_case(&trimmed))
        {
            queries.push(trimmed);
        }
    };

    let raw_words: Vec<&str> = raw_name.split_whitespace().collect();
    if raw_words.is_empty() {
        return queries;
    }

    // 1. Expanded gaming abbreviations first (e.g. "Cod MW2" -> "Call of Duty Modern Warfare II")
    let mut expanded_words: Vec<String> = Vec::with_capacity(raw_words.len());
    let mut any_expanded = false;
    for (idx, w) in raw_words.iter().enumerate() {
        let lower = w.to_ascii_lowercase();
        if let Some(exp) = expand_token(&lower, idx == 0, raw_words.len()) {
            // Avoid duplicating a prefix like "zelda botw" -> "zelda The Legend of Zelda ..."
            let exp_lower = exp.to_ascii_lowercase();
            while let Some(prev) = expanded_words.last() {
                if exp_lower
                    .split_whitespace()
                    .any(|ew| ew == prev.to_ascii_lowercase())
                {
                    expanded_words.pop();
                } else {
                    break;
                }
            }
            expanded_words.push(exp.to_string());
            any_expanded = true;
        } else {
            expanded_words.push((*w).to_string());
        }
    }
    let expanded = expanded_words.join(" ");

    // If expanded has a trailing Arabic numeral (e.g. "Grand Theft Auto 6"), also generate Roman ("Grand Theft Auto VI")
    let exp_tokens: Vec<&str> = expanded.split_whitespace().collect();
    if let Some(&last) = exp_tokens.last() {
        if let Some(rom) = arabic_to_roman_token(last) {
            let mut v = exp_tokens[..exp_tokens.len() - 1].to_vec();
            v.push(rom);
            push_unique(v.join(" "));
        }
        if let Some(ar) = roman_to_arabic_token(last) {
            let mut v = exp_tokens[..exp_tokens.len() - 1].to_vec();
            v.push(ar);
            push_unique(v.join(" "));
        }
    }

    if any_expanded {
        push_unique(expanded.clone());
    }

    // 2. Original name
    push_unique(raw_name.to_string());

    // 3. Strip trailing " 1" (e.g. "hades 1" -> "hades")
    if raw_words.len() >= 2 && *raw_words.last().unwrap() == "1" {
        push_unique(raw_words[..raw_words.len() - 1].join(" "));
    }

    queries
}

fn normalize_name(s: &str) -> String {
    s.to_ascii_lowercase()
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() { c } else { ' ' })
        .collect::<String>()
        .split_whitespace()
        .map(|w| roman_to_arabic_token(w).unwrap_or(w))
        .collect::<Vec<_>>()
        .join(" ")
}

fn match_score(query: &str, candidate: &str) -> i32 {
    let q = normalize_name(query);
    let c = normalize_name(candidate);
    if q.is_empty() || c.is_empty() {
        return -1000;
    }
    if q == c {
        return 1000;
    }
    let mut score = 0i32;
    if c.starts_with(&q) {
        score += 350;
    } else if c.contains(&q) {
        score += 200;
    }

    let q_words: Vec<&str> = q.split_whitespace().collect();
    let c_words: Vec<&str> = c.split_whitespace().collect();
    let mut hits = 0i32;
    let mut alpha_total = 0i32;
    let mut alpha_hits = 0i32;
    for qw in &q_words {
        let is_num = qw.chars().all(|ch| ch.is_ascii_digit());
        if !is_num {
            alpha_total += 1;
        }
        if c_words.contains(qw) {
            hits += 1;
            if !is_num {
                alpha_hits += 1;
            }
        } else if is_num {
            // Sequel/edition number (e.g. "6" in "GTA 6", "2" in "MW2") MUST exist in the candidate!
            score -= 550;
        }
    }
    // Never match a game solely on a shared sequel number (e.g. "gta 6" vs "Magical Drop VI")!
    if alpha_total > 0 && alpha_hits == 0 {
        return -1000;
    }
    if alpha_total >= 2 && alpha_hits * 2 < alpha_total {
        score -= 450;
    }
    score += hits * 95;
    score -= ((c_words.len() as i32) - (q_words.len() as i32)).abs() * 25;

    // Penalize DLC/soundtrack/demo/album entries unless the user explicitly queried them
    for junk in [
        "soundtrack",
        "ost",
        "demo",
        "artbook",
        "dlc",
        "season pass",
        "bundle",
        "pack",
        "upgrade",
        "dedicated server",
        "sdk",
        "album",
        "beta",
        "gunslinger",
        "in video games",
    ] {
        if c.contains(junk) && !q.contains(junk) {
            score -= 220;
        }
    }
    score
}

// ============================================================================
// Steam Store API
// ============================================================================

#[derive(Deserialize)]
struct SteamSearchResponse {
    #[serde(default)]
    items: Vec<SteamSearchItem>,
}

#[derive(Deserialize)]
struct SteamSearchItem {
    id: u32,
    name: String,
}

fn search_steam_single(client: &Client, query: &str) -> Result<Option<(i32, u32, String)>, String> {
    let encoded = urlencoding::encode(query);
    let url = format!(
        "https://store.steampowered.com/api/storesearch/?term={encoded}&l=english&cc=US"
    );
    let resp = client
        .get(&url)
        .send()
        .map_err(|e| format!("Steam search failed: {e}"))?;
    if !resp.status().is_success() {
        return Err(format!("Steam search HTTP {}", resp.status()));
    }
    let body: SteamSearchResponse = resp
        .json()
        .map_err(|e| format!("Steam search parse error: {e}"))?;

    let mut best: Option<(i32, u32, String)> = None;
    for item in body.items {
        let sc = match_score(query, &item.name);
        if best.as_ref().map(|(b, _, _)| sc > *b).unwrap_or(true) {
            best = Some((sc, item.id, item.name));
        }
    }
    Ok(best.filter(|(sc, _, _)| *sc >= 85))
}

fn search_steam_candidate(client: &Client, queries: &[String]) -> Option<PlatformCandidate> {
    let mut best_overall: Option<(i32, u32, String)> = None;
    for q in queries {
        if let Ok(Some((sc, id, name))) = search_steam_single(client, q) {
            if sc >= 900 {
                best_overall = Some((sc, id, name));
                break;
            }
            if best_overall.as_ref().map(|(b, _, _)| sc > *b).unwrap_or(true) {
                best_overall = Some((sc, id, name));
            }
        }
    }
    best_overall.map(|(score, id, title)| PlatformCandidate {
        platform: Platform::Steam,
        title,
        score,
        steam_app_id: Some(id),
        cover_urls: vec![
            format!("https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{id}/library_600x900_2x.jpg"),
            format!("https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{id}/library_600x900.jpg"),
            format!("https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{id}/library_600x900_2x.jpg"),
            format!("https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{id}/library_600x900.jpg"),
        ],
        screenshot_urls: Vec::new(),
    })
}

#[derive(Deserialize)]
struct SteamAppDetailsWrapper {
    success: bool,
    data: Option<SteamAppData>,
}

#[derive(Deserialize)]
struct SteamAppData {
    #[serde(default)]
    header_image: Option<String>,
    #[serde(default)]
    capsule_image: Option<String>,
    #[serde(default)]
    screenshots: Vec<SteamScreenshot>,
    #[serde(default)]
    movies: Vec<SteamMovie>,
    #[serde(default)]
    genres: Vec<SteamGenre>,
    #[serde(default)]
    release_date: Option<SteamReleaseDate>,
}

#[derive(Deserialize)]
struct SteamScreenshot {
    #[serde(default)]
    path_full: String,
    #[serde(default)]
    path_thumbnail: String,
}

#[derive(Deserialize)]
struct SteamMovie {
    #[serde(default)]
    name: String,
    #[serde(default)]
    highlight: bool,
    #[serde(default)]
    hls_h264: Option<String>,
    #[serde(default)]
    dash_h264: Option<String>,
    #[serde(default)]
    mp4: Option<SteamMovieStreams>,
    #[serde(default)]
    webm: Option<SteamMovieStreams>,
}

#[derive(Deserialize)]
struct SteamMovieStreams {
    #[serde(rename = "480", default)]
    q480: Option<String>,
    #[serde(default)]
    max: Option<String>,
}

#[derive(Deserialize)]
struct SteamGenre {
    description: String,
}

#[derive(Deserialize)]
struct SteamReleaseDate {
    #[serde(default)]
    date: String,
}

fn fetch_steam_details(client: &Client, app_id: u32) -> Result<Option<SteamAppData>, String> {
    let url = format!("https://store.steampowered.com/api/appdetails?appids={app_id}&l=english");
    let resp = client
        .get(&url)
        .send()
        .map_err(|e| format!("Steam appdetails failed: {e}"))?;
    if !resp.status().is_success() {
        return Err(format!("Steam appdetails HTTP {}", resp.status()));
    }
    let map: std::collections::HashMap<String, SteamAppDetailsWrapper> = resp
        .json()
        .map_err(|e| format!("Steam appdetails parse error: {e}"))?;
    Ok(map
        .into_values()
        .next()
        .and_then(|w| if w.success { w.data } else { None }))
}

fn download_image_bytes(client: &Client, url: &str) -> Option<Vec<u8>> {
    let resp = client.get(url).send().ok()?;
    if !resp.status().is_success() {
        return None;
    }
    let ct = resp
        .headers()
        .get(reqwest::header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    if !ct.is_empty() && !ct.starts_with("image/") && !ct.contains("octet-stream") {
        return None;
    }
    let bytes = resp.bytes().ok()?;
    if bytes.len() < 1500 {
        return None;
    }
    Some(bytes.to_vec())
}

fn save_optimized_image(bytes: &[u8], dest: &Path, max_width: u32) -> Result<PathBuf, String> {
    if let Some(parent) = dest.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let img = image::load_from_memory(bytes).map_err(|e| format!("Image decode failed: {e}"))?;
    let resized = if img.width() > max_width {
        let new_h = ((img.height() as f64) * (max_width as f64 / img.width() as f64))
            .round()
            .max(1.0) as u32;
        img.resize(max_width, new_h, image::imageops::FilterType::Triangle)
    } else {
        img
    };

    let mut buf = Cursor::new(Vec::new());
    resized
        .to_rgb8()
        .write_to(&mut buf, ImageFormat::Jpeg)
        .map_err(|e| format!("JPEG encode failed: {e}"))?;
    fs::write(dest, buf.into_inner()).map_err(|e| format!("Write image failed: {e}"))?;
    Ok(dest.to_path_buf())
}

fn extract_year(date_str: &str) -> Option<String> {
    for tok in date_str.split(|c: char| !c.is_ascii_digit()) {
        if tok.len() == 4 {
            if let Ok(y) = tok.parse::<u32>() {
                if (1970..=2040).contains(&y) {
                    return Some(tok.to_string());
                }
            }
        }
    }
    None
}

fn score_movie_for_gameplay(name: &str, highlight: bool) -> i32 {
    let lower = name.to_ascii_lowercase();
    let mut score = if highlight { 20 } else { 0 };
    if lower.contains("gameplay") {
        score += 200;
    }
    if lower.contains("showcase") || lower.contains("overview") || lower.contains("features") {
        score += 110;
    }
    if lower.contains("walkthrough") || lower.contains("combat") || lower.contains("build") {
        score += 90;
    }
    if lower.contains("official trailer")
        || lower.contains("release trailer")
        || lower.contains("launch trailer")
    {
        score += 70;
    }
    if lower.contains("trailer") {
        score += 25;
    }
    if lower.contains("cgi") || lower.contains("cinematic") {
        score -= 80;
    }
    if lower.contains("teaser") || lower.contains("coming soon") || lower.contains("accolades") {
        score -= 60;
    }
    if lower.contains("pre-order") || lower.contains("preorder") {
        score -= 40;
    }
    if lower.contains("reaction") || lower.contains("review") || lower.contains("breakdown") {
        score -= 150;
    }
    score
}

fn extract_movies(movies: &[SteamMovie]) -> Vec<ScrapedVideo> {
    let mut ordered: Vec<&SteamMovie> = movies.iter().collect();
    ordered.sort_by(|a, b| {
        score_movie_for_gameplay(&b.name, b.highlight)
            .cmp(&score_movie_for_gameplay(&a.name, a.highlight))
    });

    let mut out: Vec<ScrapedVideo> = Vec::new();
    for m in ordered {
        let best = m
            .mp4
            .as_ref()
            .and_then(|s| s.max.as_ref().or(s.q480.as_ref()))
            .or(m.hls_h264.as_ref())
            .or_else(|| {
                m.webm
                    .as_ref()
                    .and_then(|s| s.max.as_ref().or(s.q480.as_ref()))
            })
            .or(m.dash_h264.as_ref());
        if let Some(u) = best {
            if !u.is_empty() && !out.iter().any(|v| v.url == *u) {
                let title = if m.name.trim().is_empty() {
                    "Gameplay Trailer".to_string()
                } else {
                    m.name.trim().to_string()
                };
                out.push(ScrapedVideo {
                    title,
                    url: u.clone(),
                });
            }
        }
        if out.len() >= 6 {
            break;
        }
    }
    out
}

// ============================================================================
// Multi-Platform Consensus Triage: Steam, Nintendo, PlayStation, Xbox, GOG, Wiki
// ============================================================================

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Platform {
    Steam,
    Nintendo,
    PlayStation,
    Xbox,
    Gog,
    Wikipedia,
}

impl Platform {
    /// Preference order when multiple platforms agree on the exact same game for cover art.
    fn cover_priority(self) -> u8 {
        match self {
            Platform::Steam => 6,       // Crisp 600x900 vertical library cover
            Platform::Nintendo => 5,    // Official Switch/WiiU/3DS packshot
            Platform::Xbox => 4,        // Official Microsoft Store Poster / BoxArt
            Platform::PlayStation => 3, // Official PSN cover
            Platform::Gog => 2,         // Official GOG vertical cover
            Platform::Wikipedia => 1,   // Official Fair Use box art
        }
    }
}

#[derive(Debug, Clone)]
struct PlatformCandidate {
    platform: Platform,
    title: String,
    score: i32,
    steam_app_id: Option<u32>,
    cover_urls: Vec<String>,
    screenshot_urls: Vec<String>,
}

#[derive(Debug, Clone)]
struct ConsensusResult {
    canonical_title: String,
    steam_app_id: Option<u32>,
    cover_urls: Vec<String>,
    screenshot_urls: Vec<String>,
}

fn resolve_consensus(candidates: Vec<PlatformCandidate>, fallback_title: &str) -> Option<ConsensusResult> {
    if candidates.is_empty() {
        return None;
    }

    // Group candidates by normalized canonical title so agreeing platforms vote together!
    let mut groups: std::collections::HashMap<String, Vec<PlatformCandidate>> =
        std::collections::HashMap::new();
    for c in candidates {
        let key = normalize_name(&c.title);
        if key.is_empty() {
            continue;
        }
        groups.entry(key).or_default().push(c);
    }

    let mut best_group: Option<(i32, Vec<PlatformCandidate>)> = None;
    for (_, grp) in groups {
        let max_score = grp.iter().map(|c| c.score).max().unwrap_or(-1000);
        // Count distinct platforms agreeing on this exact game
        let mut seen_plats: Vec<Platform> = Vec::new();
        for c in &grp {
            if !seen_plats.contains(&c.platform) {
                seen_plats.push(c.platform);
            }
        }
        let consensus_bonus = ((seen_plats.len().saturating_sub(1)) as i32) * 260;
        let has_cover_bonus = if grp.iter().any(|c| !c.cover_urls.is_empty()) {
            40
        } else {
            0
        };
        let total = max_score + consensus_bonus + has_cover_bonus;
        if best_group.as_ref().map(|(b, _)| total > *b).unwrap_or(true) {
            best_group = Some((total, grp));
        }
    }

    let (_, mut winners) = best_group?;
    winners.sort_by(|a, b| {
        b.platform
            .cover_priority()
            .cmp(&a.platform.cover_priority())
            .then_with(|| b.score.cmp(&a.score))
    });

    let canonical_title = winners
        .first()
        .map(|w| w.title.clone())
        .filter(|t| !t.is_empty())
        .unwrap_or_else(|| fallback_title.to_string());
    let steam_app_id = winners.iter().find_map(|w| w.steam_app_id);

    let mut cover_urls = Vec::new();
    let mut screenshot_urls = Vec::new();
    for w in winners {
        for u in w.cover_urls {
            if !cover_urls.contains(&u) {
                cover_urls.push(u);
            }
        }
        for u in w.screenshot_urls {
            if !screenshot_urls.contains(&u) {
                screenshot_urls.push(u);
            }
        }
    }

    Some(ConsensusResult {
        canonical_title,
        steam_app_id,
        cover_urls,
        screenshot_urls,
    })
}

// --- Nintendo Official Europe Solr API (Switch / Wii U / 3DS / Classics) ---

#[derive(Deserialize)]
struct NintendoResp {
    response: Option<NintendoDocs>,
}

#[derive(Deserialize)]
struct NintendoDocs {
    #[serde(default)]
    docs: Vec<NintendoDoc>,
}

#[derive(Deserialize)]
struct NintendoDoc {
    #[serde(default)]
    title: String,
    #[serde(default)]
    image_url: Option<String>,
    #[serde(default)]
    image_url_sq_s: Option<String>,
    #[serde(default)]
    image_url_h2x1_s: Option<String>,
}

fn search_nintendo_candidate(client: &Client, queries: &[String]) -> Option<PlatformCandidate> {
    let mut best: Option<PlatformCandidate> = None;
    for q in queries.iter().take(2) {
        let enc = urlencoding::encode(q);
        let url = format!(
            "https://searching.nintendo-europe.com/en/select?q={enc}&fq=type:GAME&rows=6&wt=json"
        );
        let Ok(resp) = client.get(&url).send() else {
            continue;
        };
        if !resp.status().is_success() {
            continue;
        }
        let Ok(body) = resp.json::<NintendoResp>() else {
            continue;
        };
        let Some(docs) = body.response.map(|r| r.docs) else {
            continue;
        };
        for doc in docs {
            let sc = match_score(q, &doc.title);
            if sc < 85 {
                continue;
            }
            let mut covers = Vec::new();
            for u in [doc.image_url, doc.image_url_sq_s, doc.image_url_h2x1_s]
                .into_iter()
                .flatten()
            {
                let full = if u.starts_with("//") {
                    format!("https:{u}")
                } else {
                    u
                };
                if full.starts_with("http") && !covers.contains(&full) {
                    covers.push(full);
                }
            }
            if covers.is_empty() {
                continue;
            }
            if best.as_ref().map(|b| sc > b.score).unwrap_or(true) {
                best = Some(PlatformCandidate {
                    platform: Platform::Nintendo,
                    title: doc.title,
                    score: sc,
                    steam_app_id: None,
                    cover_urls: covers,
                    screenshot_urls: Vec::new(),
                });
            }
        }
        if best.as_ref().map(|b| b.score >= 900).unwrap_or(false) {
            break;
        }
    }
    best
}

// --- PlayStation Store Official Chihiro API (PS4 / PS5) ---

#[derive(Deserialize)]
struct PsResp {
    #[serde(default)]
    links: Vec<PsItem>,
}

#[derive(Deserialize)]
struct PsItem {
    #[serde(default)]
    name: String,
    #[serde(rename = "game_contentType", default)]
    game_content_type: Option<String>,
    #[serde(default)]
    images: Vec<PsImage>,
}

#[derive(Deserialize)]
struct PsImage {
    #[serde(default)]
    url: String,
}

fn search_playstation_candidate(client: &Client, queries: &[String]) -> Option<PlatformCandidate> {
    let mut best: Option<PlatformCandidate> = None;
    for q in queries.iter().take(2) {
        let enc = urlencoding::encode(q);
        let url = format!(
            "https://store.playstation.com/store/api/chihiro/00_09_000/tumbler/US/en/999/{enc}?suggested_size=6&mode=game"
        );
        let Ok(resp) = client
            .get(&url)
            .header(reqwest::header::USER_AGENT, "Mozilla/5.0")
            .send()
        else {
            continue;
        };
        if !resp.status().is_success() {
            continue;
        }
        let Ok(body) = resp.json::<PsResp>() else {
            continue;
        };
        for item in body.links {
            let mut sc = match_score(q, &item.name);
            if let Some(ref ct) = item.game_content_type {
                let ctl = ct.to_ascii_lowercase();
                if ctl.contains("full game") {
                    sc += 45;
                } else if ctl.contains("add-on") || ctl.contains("avatar") || ctl.contains("theme") {
                    sc -= 220;
                }
            }
            if sc < 85 {
                continue;
            }
            let covers: Vec<String> = item
                .images
                .into_iter()
                .map(|i| i.url)
                .filter(|u| u.starts_with("http"))
                .collect();
            if covers.is_empty() {
                continue;
            }
            if best.as_ref().map(|b| sc > b.score).unwrap_or(true) {
                best = Some(PlatformCandidate {
                    platform: Platform::PlayStation,
                    title: item.name,
                    score: sc,
                    steam_app_id: None,
                    cover_urls: covers,
                    screenshot_urls: Vec::new(),
                });
            }
        }
        if best.as_ref().map(|b| b.score >= 900).unwrap_or(false) {
            break;
        }
    }
    best
}

// --- Xbox / Microsoft Store Official DisplayCatalog API ---

#[derive(Deserialize)]
struct XboxResp {
    #[serde(rename = "Products", default)]
    products: Vec<XboxProduct>,
}

#[derive(Deserialize)]
struct XboxProduct {
    #[serde(rename = "LocalizedProperties", default)]
    localized: Vec<XboxLocalized>,
}

#[derive(Deserialize)]
struct XboxLocalized {
    #[serde(rename = "ProductTitle", default)]
    title: String,
    #[serde(rename = "Images", default)]
    images: Vec<XboxImage>,
}

#[derive(Deserialize)]
struct XboxImage {
    #[serde(rename = "ImagePurpose", default)]
    purpose: String,
    #[serde(rename = "Uri", default)]
    uri: String,
}

fn search_xbox_candidate(client: &Client, queries: &[String]) -> Option<PlatformCandidate> {
    let mut best: Option<PlatformCandidate> = None;
    for q in queries.iter().take(2) {
        let enc = urlencoding::encode(q);
        let url = format!(
            "https://displaycatalog.mp.microsoft.com/v7.0/productFamilies/Games/products?query={enc}&market=US&languages=en-US"
        );
        let Ok(resp) = client.get(&url).send() else {
            continue;
        };
        if !resp.status().is_success() {
            continue;
        }
        let Ok(body) = resp.json::<XboxResp>() else {
            continue;
        };
        for prod in body.products.into_iter().take(8) {
            let Some(loc) = prod.localized.into_iter().next() else {
                continue;
            };
            let sc = match_score(q, &loc.title);
            if sc < 85 {
                continue;
            }
            let mut posters = Vec::new();
            let mut boxart = Vec::new();
            let mut shots = Vec::new();
            for img in loc.images {
                if img.uri.is_empty() {
                    continue;
                }
                let full = if img.uri.starts_with("//") {
                    format!("https:{}", img.uri)
                } else {
                    img.uri
                };
                match img.purpose.as_str() {
                    "Poster" => posters.push(full),
                    "BoxArt" | "BrandedKeyArt" => boxart.push(full),
                    "Screenshot" | "SuperHeroArt" => shots.push(full),
                    _ => {}
                }
            }
            posters.extend(boxart);
            if posters.is_empty() && shots.is_empty() {
                continue;
            }
            if best.as_ref().map(|b| sc > b.score).unwrap_or(true) {
                best = Some(PlatformCandidate {
                    platform: Platform::Xbox,
                    title: loc.title,
                    score: sc,
                    steam_app_id: None,
                    cover_urls: posters,
                    screenshot_urls: shots.into_iter().take(MAX_SCREENSHOTS).collect(),
                });
            }
        }
        if best.as_ref().map(|b| b.score >= 900).unwrap_or(false) {
            break;
        }
    }
    best
}

// --- GOG Catalog & Wikipedia (with pilicense=any for Fair Use box art!) ---

#[derive(Deserialize)]
struct GogCatalogResponse {
    #[serde(default)]
    products: Vec<GogProduct>,
}

#[derive(Deserialize)]
struct GogProduct {
    #[serde(default)]
    title: String,
    #[serde(rename = "coverVertical", default)]
    cover_vertical: Option<String>,
    #[serde(rename = "coverHorizontal", default)]
    cover_horizontal: Option<String>,
    #[serde(default)]
    screenshots: Vec<String>,
}

fn search_gog_candidate(client: &Client, queries: &[String]) -> Option<PlatformCandidate> {
    let mut best: Option<PlatformCandidate> = None;
    for q in queries.iter().take(2) {
        let encoded = urlencoding::encode(q);
        let url = format!("https://catalog.gog.com/v1/catalog?query=like:{encoded}&limit=5");
        let Ok(resp) = client.get(&url).send() else {
            continue;
        };
        if !resp.status().is_success() {
            continue;
        }
        let Ok(body) = resp.json::<GogCatalogResponse>() else {
            continue;
        };
        for prod in body.products {
            let sc = match_score(q, &prod.title);
            if sc < 85 {
                continue;
            }
            let covers: Vec<String> = [prod.cover_vertical, prod.cover_horizontal]
                .into_iter()
                .flatten()
                .collect();
            let shots: Vec<String> = prod
                .screenshots
                .into_iter()
                .map(|s| s.replace("{formatter}", "ggvgm_2x"))
                .take(MAX_SCREENSHOTS)
                .collect();
            if best.as_ref().map(|b| sc > b.score).unwrap_or(true) {
                best = Some(PlatformCandidate {
                    platform: Platform::Gog,
                    title: prod.title,
                    score: sc,
                    steam_app_id: None,
                    cover_urls: covers,
                    screenshot_urls: shots,
                });
            }
        }
        if best.as_ref().map(|b| b.score >= 900).unwrap_or(false) {
            break;
        }
    }
    best
}

fn is_raster_image_url(url: &str) -> bool {
    let base = url.split('?').next().unwrap_or(url).to_ascii_lowercase();
    base.ends_with(".jpg")
        || base.ends_with(".jpeg")
        || base.ends_with(".png")
        || base.ends_with(".webp")
}

/// Search Wikipedia WITH `&pilicense=any` so non-free Fair Use official game box art is returned!
fn search_wikipedia_candidate(client: &Client, queries: &[String]) -> Option<PlatformCandidate> {
    let mut best: Option<PlatformCandidate> = None;

    for q in queries.iter().take(2) {
        for suffix in ["", " video game"] {
            let full_q = format!("{q}{suffix}");
            let encoded = urlencoding::encode(&full_q);
            let url = format!(
                "https://en.wikipedia.org/w/api.php?action=query&generator=search&gsrsearch={encoded}&gsrlimit=5&prop=pageimages&pilicense=any&piprop=original|thumbnail&pithumbsize=600&format=json"
            );
            let Ok(resp) = client.get(&url).send() else {
                continue;
            };
            if !resp.status().is_success() {
                continue;
            }
            let Ok(val) = resp.json::<serde_json::Value>() else {
                continue;
            };
            let Some(pages) = val.pointer("/query/pages").and_then(|p| p.as_object()) else {
                continue;
            };
            for page in pages.values() {
                let title = page.get("title").and_then(|v| v.as_str()).unwrap_or("");
                let clean_title = title.split('(').next().unwrap_or(title).trim();
                let mut sc = match_score(q, clean_title);
                if title.to_ascii_lowercase().contains("video game") {
                    sc += 120;
                }
                if title.to_ascii_lowercase().contains("album")
                    || title.to_ascii_lowercase().contains("soundtrack")
                    || title.to_ascii_lowercase().contains("in video games")
                    || title.to_ascii_lowercase().contains("film")
                {
                    sc -= 300;
                }
                if sc < 85 {
                    continue;
                }

                let mut covers = Vec::new();
                if let Some(src) = page
                    .pointer("/original/source")
                    .and_then(|v| v.as_str())
                    .filter(|u| is_raster_image_url(u))
                {
                    covers.push(src.to_string());
                }
                if let Some(src) = page
                    .pointer("/thumbnail/source")
                    .and_then(|v| v.as_str())
                    .filter(|u| is_raster_image_url(u))
                {
                    if !covers.iter().any(|u| u == src) {
                        covers.push(src.to_string());
                    }
                }
                if covers.is_empty() {
                    continue;
                }
                if best.as_ref().map(|b| sc > b.score).unwrap_or(true) {
                    best = Some(PlatformCandidate {
                        platform: Platform::Wikipedia,
                        title: clean_title.to_string(),
                        score: sc,
                        steam_app_id: None,
                        cover_urls: covers,
                        screenshot_urls: Vec::new(),
                    });
                }
            }
            if best.as_ref().map(|b| b.score >= 950).unwrap_or(false) {
                return best;
            }
        }
    }
    best
}

// ============================================================================
// Dailymotion Public API Backup (Direct Trailers — Zero Bot Check / No Cookies)
// ============================================================================

#[derive(Deserialize)]
struct DmSearchResponse {
    #[serde(default)]
    list: Vec<DmVideoItem>,
}

#[derive(Deserialize)]
struct DmVideoItem {
    #[serde(default)]
    id: String,
    #[serde(default)]
    title: String,
    #[serde(default)]
    duration: u64,
    #[serde(default)]
    views_total: u64,
    #[serde(default)]
    thumbnail_720_url: Option<String>,
}

fn title_matches_any_query(title: &str, queries: &[String]) -> i32 {
    let norm_title = normalize_name(title);
    let t_words: Vec<&str> = norm_title.split_whitespace().collect();
    let mut best = -1000i32;

    for q in queries {
        let norm_q = normalize_name(q);
        let q_words: Vec<&str> = norm_q
            .split_whitespace()
            .filter(|w| !matches!(*w, "the" | "of" | "and" | "in" | "a"))
            .collect();
        if q_words.is_empty() {
            continue;
        }
        let mut sc = 0i32;
        if norm_title.contains(&norm_q) {
            sc += 300;
        }
        let hits = q_words.iter().filter(|qw| t_words.contains(qw)).count();
        let missing_digit = q_words
            .iter()
            .any(|qw| qw.chars().all(|ch| ch.is_ascii_digit()) && !t_words.contains(qw));
        if missing_digit {
            sc -= 500;
        }
        if hits == q_words.len() {
            sc += 220;
        } else if hits * 2 >= q_words.len() && hits >= 1 {
            sc += (hits as i32) * 70;
        } else {
            sc -= 300;
        }
        if sc > best {
            best = sc;
        }
    }
    best
}

fn scrape_dailymotion_trailers(
    client: &Client,
    queries: &[String],
) -> (Vec<ScrapedVideo>, Vec<String>) {
    let best_q = queries.first().map(String::as_str).unwrap_or("");
    if best_q.is_empty() {
        return (Vec::new(), Vec::new());
    }

    let mut raw_items: Vec<DmVideoItem> = Vec::new();
    let searches = [
        (format!("{best_q} gameplay trailer"), "relevance"),
        (format!("{best_q} official trailer"), "visited"),
        (format!("{best_q} trailer"), "relevance"),
    ];

    for (sq, sort) in searches {
        let enc = urlencoding::encode(&sq);
        let url = format!(
            "https://api.dailymotion.com/videos?search={enc}&fields=id,title,duration,views_total,thumbnail_720_url&flags=no_live&sort={sort}&limit=10"
        );
        let Ok(resp) = client.get(&url).send() else {
            continue;
        };
        if !resp.status().is_success() {
            continue;
        }
        let Ok(body) = resp.json::<DmSearchResponse>() else {
            continue;
        };
        for item in body.list {
            if item.id.is_empty() || item.duration < 25 || item.duration > 1800 {
                continue;
            }
            if !raw_items.iter().any(|x| x.id == item.id) {
                raw_items.push(item);
            }
        }
    }

    // Score & keep only items that genuinely match the game name
    let mut scored: Vec<(i32, DmVideoItem)> = raw_items
        .into_iter()
        .filter_map(|item| {
            let rel = title_matches_any_query(&item.title, queries);
            if rel < 80 {
                return None;
            }
            let gp = score_movie_for_gameplay(&item.title, false);
            let views_bonus = ((item.views_total as f64 + 1.0).log10() * 25.0) as i32;
            // Slightly prefer concise trailers (45s..360s) over 25-minute streams
            let dur_bonus = if (45..=360).contains(&item.duration) {
                40
            } else {
                0
            };
            Some((rel + gp + views_bonus + dur_bonus, item))
        })
        .collect();

    scored.sort_by(|a, b| b.0.cmp(&a.0));

    let mut videos = Vec::new();
    let mut thumbs = Vec::new();
    for (_, item) in scored.into_iter().take(6) {
        if let Some(t) = item.thumbnail_720_url {
            if !t.is_empty() && !thumbs.contains(&t) {
                thumbs.push(t);
            }
        }
        videos.push(ScrapedVideo {
            title: item.title,
            url: format!("https://www.dailymotion.com/video/{}", item.id),
        });
    }
    (videos, thumbs)
}

// ============================================================================
// YouTube Backup Scraper (HD Gameplay Stills + Secondary Trailer Fallback)
// ============================================================================

struct YtEntry {
    video_id: String,
    title: String,
}

fn collect_yt_video_renderers(val: &serde_json::Value, out: &mut Vec<YtEntry>) {
    if out.len() >= 18 {
        return;
    }
    match val {
        serde_json::Value::Object(map) => {
            if let Some(vr) = map.get("videoRenderer") {
                if let Some(vid) = vr.get("videoId").and_then(|v| v.as_str()) {
                    if vid.len() == 11 && !out.iter().any(|e| e.video_id == vid) {
                        let title = vr
                            .pointer("/title/runs/0/text")
                            .and_then(|v| v.as_str())
                            .or_else(|| vr.pointer("/title/simpleText").and_then(|v| v.as_str()))
                            .unwrap_or("Gameplay Video")
                            .to_string();
                        // Skip Shorts (< 40s or marked #shorts)
                        let lower = title.to_ascii_lowercase();
                        if !lower.contains("#shorts") && !lower.contains("#short") {
                            out.push(YtEntry {
                                video_id: vid.to_string(),
                                title,
                            });
                        }
                    }
                }
                return;
            }
            for v in map.values() {
                collect_yt_video_renderers(v, out);
            }
        }
        serde_json::Value::Array(arr) => {
            for v in arr {
                collect_yt_video_renderers(v, out);
            }
        }
        _ => {}
    }
}

fn search_youtube_entries(client: &Client, query: &str) -> Vec<YtEntry> {
    let encoded = urlencoding::encode(query);
    let url = format!("https://www.youtube.com/results?search_query={encoded}&hl=en");
    let Ok(resp) = client
        .get(&url)
        .header(
            reqwest::header::USER_AGENT,
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        )
        .header(reqwest::header::ACCEPT_LANGUAGE, "en-US,en;q=0.9")
        .send()
    else {
        return Vec::new();
    };
    if !resp.status().is_success() {
        return Vec::new();
    }
    let Ok(html) = resp.text() else {
        return Vec::new();
    };

    // Extract `var ytInitialData = {...};` JSON object cleanly
    let markers = ["var ytInitialData = ", "window[\"ytInitialData\"] = "];
    for marker in markers {
        if let Some(pos) = html.find(marker) {
            let rest = &html[pos + marker.len()..];
            if let Some(end) = rest.find(";</script>") {
                let json_str = &rest[..end];
                if let Ok(val) = serde_json::from_str::<serde_json::Value>(json_str) {
                    let mut out = Vec::new();
                    collect_yt_video_renderers(&val, &mut out);
                    if !out.is_empty() {
                        return out;
                    }
                }
            }
        }
    }
    Vec::new()
}

fn scrape_youtube_trailers(client: &Client, best_name: &str) -> Vec<ScrapedVideo> {
    let mut entries = search_youtube_entries(client, &format!("{best_name} official gameplay trailer"));
    if entries.is_empty() {
        entries = search_youtube_entries(client, &format!("{best_name} gameplay trailer"));
    }
    entries.sort_by(|a, b| {
        let sa = score_movie_for_gameplay(&a.title, false)
            + if normalize_name(&a.title).contains(&normalize_name(best_name)) {
                120
            } else {
                0
            };
        let sb = score_movie_for_gameplay(&b.title, false)
            + if normalize_name(&b.title).contains(&normalize_name(best_name)) {
                120
            } else {
                0
            };
        sb.cmp(&sa)
    });

    entries
        .into_iter()
        .take(6)
        .map(|e| ScrapedVideo {
            title: e.title,
            url: format!("https://www.youtube.com/watch?v={}", e.video_id),
        })
        .collect()
}

fn scrape_youtube_gameplay_stills(
    client: &Client,
    best_name: &str,
    sdir: &Path,
    tx: &Sender<ScrapeEvent>,
    ctx: &egui::Context,
    game_id: &str,
) -> Vec<PathBuf> {
    let mut entries = search_youtube_entries(client, &format!("{best_name} gameplay no commentary"));
    if entries.len() < 4 {
        let extra = search_youtube_entries(client, &format!("{best_name} official trailer"));
        for e in extra {
            if !entries.iter().any(|x| x.video_id == e.video_id) {
                entries.push(e);
            }
        }
    }

    let _ = fs::create_dir_all(sdir);
    let mut saved_paths = Vec::new();
    for entry in entries {
        if saved_paths.len() >= MAX_SCREENSHOTS {
            break;
        }
        // Prefer 1280x720 maxresdefault.jpg (no black bars!)
        let maxres = format!("https://i.ytimg.com/vi/{}/maxresdefault.jpg", entry.video_id);
        let bytes = download_image_bytes(client, &maxres);
        let Some(b) = bytes else {
            continue;
        };
        let dest = sdir.join(format!("{:02}.jpg", saved_paths.len()));
        if let Ok(saved) = save_optimized_image(&b, &dest, MAX_SCREENSHOT_WIDTH) {
            saved_paths.push(saved.clone());
            let _ = tx.send(ScrapeEvent::ScreenshotReady {
                game_id: game_id.to_string(),
                screenshot_path: saved,
            });
            ctx.request_repaint();
        }
    }
    saved_paths
}

// ============================================================================
// Main Multi-Tier Scrape Runner
// ============================================================================

fn run_scrape_job(
    paths: &AppPaths,
    job: &ScrapeJob,
    tx: &Sender<ScrapeEvent>,
    ctx: &egui::Context,
) -> Result<ScrapeEvent, String> {
    let client = build_client(&job.proxy_url)?;
    let cover_dest = paths.cover_path_for(&job.game_id, "jpg");
    let sdir = paths.game_screenshots_dir(&job.game_id);

    let mut queries = build_search_queries(&job.game_name);
    let mut best_query = queries
        .first()
        .cloned()
        .unwrap_or_else(|| job.game_name.clone());

    let mut steam_app_id = job.steam_app_id;
    let mut consensus_covers: Vec<String> = Vec::new();
    let mut consensus_shots: Vec<String> = Vec::new();

    // Multi-Platform Consensus Triage across Steam, Nintendo, PlayStation, Xbox, GOG & Wikipedia!
    if steam_app_id.is_none() {
        let mut candidates: Vec<PlatformCandidate> = Vec::new();

        // Check Steam first; if exact match (>=950), take the fast path for crisp Steam assets
        let steam_cand = search_steam_candidate(&client, &queries);
        let exact_steam = steam_cand.as_ref().map(|c| c.score >= 950).unwrap_or(false);
        if let Some(sc) = steam_cand {
            candidates.push(sc);
        }

        if !exact_steam {
            // Query Nintendo, PlayStation, Xbox, GOG, and Wikipedia for consensus voting!
            if let Some(c) = search_nintendo_candidate(&client, &queries) {
                candidates.push(c);
            }
            if let Some(c) = search_playstation_candidate(&client, &queries) {
                candidates.push(c);
            }
            if let Some(c) = search_xbox_candidate(&client, &queries) {
                candidates.push(c);
            }
            if let Some(c) = search_gog_candidate(&client, &queries) {
                candidates.push(c);
            }
            if let Some(c) = search_wikipedia_candidate(&client, &queries) {
                candidates.push(c);
            }
        }

        if let Some(cons) = resolve_consensus(candidates, &best_query) {
            steam_app_id = cons.steam_app_id;
            consensus_covers = cons.cover_urls;
            consensus_shots = cons.screenshot_urls;
            if !cons.canonical_title.is_empty()
                && !queries
                    .iter()
                    .any(|q| q.eq_ignore_ascii_case(&cons.canonical_title))
            {
                best_query = cons.canonical_title.clone();
                queries.insert(0, cons.canonical_title);
            }
        }
    }

    let mut cover_path: Option<PathBuf> = if !job.force && cover_dest.is_file() {
        Some(cover_dest.clone())
    } else {
        None
    };
    let mut screenshot_paths: Vec<PathBuf> = Vec::new();
    let mut videos: Vec<ScrapedVideo> = Vec::new();
    let mut year: Option<String> = None;
    let mut tag: Option<String> = None;

    // Tier 1: Steam Store details (if consensus picked a Steam app)
    if let Some(app_id) = steam_app_id {
        let details = fetch_steam_details(&client, app_id).ok().flatten();

        if cover_path.is_none() {
            let mut candidates = vec![
                format!("https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/library_600x900_2x.jpg"),
                format!("https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/library_600x900.jpg"),
                format!("https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{app_id}/library_600x900_2x.jpg"),
                format!("https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{app_id}/library_600x900.jpg"),
            ];
            if let Some(ref d) = details {
                if let Some(ref h) = d.header_image {
                    candidates.push(h.clone());
                }
                if let Some(ref c) = d.capsule_image {
                    candidates.push(c.clone());
                }
            }
            for url in candidates {
                if let Some(bytes) = download_image_bytes(&client, &url) {
                    if let Ok(saved) = save_optimized_image(&bytes, &cover_dest, 720) {
                        cover_path = Some(saved.clone());
                        let _ = tx.send(ScrapeEvent::CoverReady {
                            game_id: job.game_id.clone(),
                            cover_path: saved,
                            steam_app_id: Some(app_id),
                        });
                        ctx.request_repaint();
                        break;
                    }
                }
            }
        }

        if let Some(d) = details {
            if let Some(rd) = d.release_date {
                year = extract_year(&rd.date);
            }
            if let Some(g) = d.genres.first() {
                tag = Some(g.description.clone());
            }
            videos = extract_movies(&d.movies);

            let _ = fs::create_dir_all(&sdir);
            for (idx, ss) in d.screenshots.into_iter().take(MAX_SCREENSHOTS).enumerate() {
                let dest = sdir.join(format!("{idx:02}.jpg"));
                if !job.force && dest.is_file() {
                    screenshot_paths.push(dest);
                    continue;
                }
                let primary = if !ss.path_full.is_empty() {
                    ss.path_full.as_str()
                } else {
                    ss.path_thumbnail.as_str()
                };
                let bytes = download_image_bytes(&client, primary).or_else(|| {
                    if !ss.path_thumbnail.is_empty() && ss.path_thumbnail != primary {
                        download_image_bytes(&client, &ss.path_thumbnail)
                    } else {
                        None
                    }
                });
                if let Some(b) = bytes {
                    if let Ok(saved) = save_optimized_image(&b, &dest, MAX_SCREENSHOT_WIDTH) {
                        screenshot_paths.push(saved.clone());
                        let _ = tx.send(ScrapeEvent::ScreenshotReady {
                            game_id: job.game_id.clone(),
                            screenshot_path: saved,
                        });
                        ctx.request_repaint();
                    }
                }
            }
        }
    }

    // Tier 2: Download cover & official screenshots from consensus platform winner (Nintendo, PlayStation, Xbox, GOG, Wikipedia)
    if cover_path.is_none() {
        for url in &consensus_covers {
            if let Some(bytes) = download_image_bytes(&client, url) {
                if let Ok(saved) = save_optimized_image(&bytes, &cover_dest, 720) {
                    cover_path = Some(saved.clone());
                    let _ = tx.send(ScrapeEvent::CoverReady {
                        game_id: job.game_id.clone(),
                        cover_path: saved,
                        steam_app_id,
                    });
                    ctx.request_repaint();
                    break;
                }
            }
        }
    }
    if screenshot_paths.is_empty() && !consensus_shots.is_empty() {
        let _ = fs::create_dir_all(&sdir);
        for url in consensus_shots.into_iter().take(MAX_SCREENSHOTS) {
            let dest = sdir.join(format!("{:02}.jpg", screenshot_paths.len()));
            if let Some(bytes) = download_image_bytes(&client, &url) {
                if let Ok(saved) = save_optimized_image(&bytes, &dest, MAX_SCREENSHOT_WIDTH) {
                    screenshot_paths.push(saved.clone());
                    let _ = tx.send(ScrapeEvent::ScreenshotReady {
                        game_id: job.game_id.clone(),
                        screenshot_path: saved,
                    });
                    ctx.request_repaint();
                }
            }
        }
    }

    // Tier 3: Dailymotion (zero bot-check trailers) + YouTube HD gameplay stills using the canonical consensus title!
    let mut dm_thumbs: Vec<String> = Vec::new();
    if videos.is_empty() {
        let (dm_vids, thumbs) = scrape_dailymotion_trailers(&client, &queries);
        dm_thumbs = thumbs;
        if !dm_vids.is_empty() {
            videos = dm_vids;
        } else {
            videos = scrape_youtube_trailers(&client, &best_query);
        }
    }
    if screenshot_paths.is_empty() {
        screenshot_paths =
            scrape_youtube_gameplay_stills(&client, &best_query, &sdir, tx, ctx, &job.game_id);
        // Supplement with Dailymotion 720p thumbnails if still short on screenshots
        if screenshot_paths.len() < 4 && !dm_thumbs.is_empty() {
            let _ = fs::create_dir_all(&sdir);
            for url in dm_thumbs {
                if screenshot_paths.len() >= MAX_SCREENSHOTS {
                    break;
                }
                if let Some(bytes) = download_image_bytes(&client, &url) {
                    let dest = sdir.join(format!("{:02}.jpg", screenshot_paths.len()));
                    if let Ok(saved) = save_optimized_image(&bytes, &dest, MAX_SCREENSHOT_WIDTH) {
                        screenshot_paths.push(saved.clone());
                        let _ = tx.send(ScrapeEvent::ScreenshotReady {
                            game_id: job.game_id.clone(),
                            screenshot_path: saved,
                        });
                        ctx.request_repaint();
                    }
                }
            }
        }
    }

    // Last-resort cover fallback: use first gameplay still if even Wikipedia had no box art
    if cover_path.is_none() {
        if let Some(first_ss) = screenshot_paths.first() {
            if fs::copy(first_ss, &cover_dest).is_ok() {
                cover_path = Some(cover_dest.clone());
                let _ = tx.send(ScrapeEvent::CoverReady {
                    game_id: job.game_id.clone(),
                    cover_path: cover_dest,
                    steam_app_id,
                });
                ctx.request_repaint();
            }
        }
    }

    Ok(ScrapeEvent::Finished {
        game_id: job.game_id.clone(),
        steam_app_id,
        cover_path,
        screenshots: screenshot_paths,
        videos,
        year,
        tag,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn expands_common_game_abbreviations() {
        let q_cod = build_search_queries("Cod MW2");
        assert!(q_cod.iter().any(|s| s == "Call of Duty Modern Warfare II"));
        assert!(q_cod.iter().any(|s| s == "Call of Duty Modern Warfare 2"));

        let q_gta = build_search_queries("gta 6");
        assert!(q_gta.iter().any(|s| s == "Grand Theft Auto VI"));
        assert!(q_gta.iter().any(|s| s == "Grand Theft Auto 6"));

        let q_hades = build_search_queries("hades 1");
        assert!(q_hades.iter().any(|s| s == "hades"));
    }

    #[test]
    fn rejects_wrong_sequel_number() {
        assert!(match_score("Grand Theft Auto 6", "Grand Theft Auto VI") >= 900);
        assert!(match_score("Grand Theft Auto 6", "Grand Theft Auto V") < 0);
        assert!(
            match_score(
                "Grand Theft Auto 6",
                "Grand Theft Auto: Vice City - The Definitive Edition"
            ) < 0
        );
        assert!(match_score("gta 6", "Magical Drop VI") < 0);
    }

    #[test]
    fn scores_base_game_above_dlc_and_soundtrack() {
        let base = match_score("Cyberpunk 2077", "Cyberpunk 2077");
        let ost = match_score("Cyberpunk 2077", "Cyberpunk 2077 Original Soundtrack");
        let dlc = match_score("Cyberpunk 2077", "Cyberpunk 2077: Phantom Liberty Bundle");
        assert!(base > ost);
        assert!(base > dlc);
    }

    #[test]
    fn ranks_gameplay_trailer_above_cgi_and_launch() {
        let gp = score_movie_for_gameplay("ELDEN RING Official Gameplay Trailer", true);
        let showcase = score_movie_for_gameplay("Hades II - v1.0 Showcase", true);
        let launch = score_movie_for_gameplay("ELDEN RING Launch Trailer", true);
        let cgi = score_movie_for_gameplay("ELDEN RING CGI Trailer", true);
        assert!(gp > showcase);
        assert!(showcase > launch);
        assert!(launch > cgi);
    }

    #[test]
    fn consensus_prefers_multi_platform_agreement() {
        let cands = vec![
            PlatformCandidate {
                platform: Platform::Gog,
                title: "Random Indie Game".into(),
                score: 300,
                steam_app_id: None,
                cover_urls: vec!["https://gog.example/wrong.jpg".into()],
                screenshot_urls: vec![],
            },
            PlatformCandidate {
                platform: Platform::Nintendo,
                title: "Super Mario Odyssey".into(),
                score: 260,
                steam_app_id: None,
                cover_urls: vec!["https://nintendo.example/mario.jpg".into()],
                screenshot_urls: vec![],
            },
            PlatformCandidate {
                platform: Platform::Wikipedia,
                title: "Super Mario Odyssey".into(),
                score: 250,
                steam_app_id: None,
                cover_urls: vec!["https://wiki.example/mario.jpg".into()],
                screenshot_urls: vec![],
            },
        ];
        let winner = resolve_consensus(cands, "mario odyssey").unwrap();
        assert_eq!(winner.canonical_title, "Super Mario Odyssey");
        // Nintendo packshot prioritized ahead of Wikipedia when both agree
        assert_eq!(winner.cover_urls[0], "https://nintendo.example/mario.jpg");
    }

    #[test]
    fn extracts_release_year() {
        assert_eq!(extract_year("Dec 10, 2020"), Some("2020".into()));
        assert_eq!(extract_year("Coming Soon"), None);
    }
}
