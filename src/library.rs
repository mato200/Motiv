use std::fs;
use std::path::{Path, PathBuf};

/// Folder names that never describe the game itself (e.g. Game/Binaries/Win64/game.exe).
const BINARY_DIRS: &[&str] = &[
    "bin",
    "bin64",
    "bin32",
    "x64",
    "x86",
    "win64",
    "win32",
    "binaries",
    "release",
    "retail",
    "game",
    "shipping",
    "launcher",
    "client",
];

#[derive(Debug, Clone)]
pub struct ExtractedGame {
    pub name: String,
    pub shortcut_path: String,
    pub steam_app_id: Option<u32>,
}

fn name_from_target(target: &Path) -> String {
    let mut parent = target.parent();
    for _ in 0..4 {
        if let Some(p) = parent {
            if let Some(fname) = p.file_name().and_then(|s| s.to_str()) {
                if BINARY_DIRS.contains(&fname.to_ascii_lowercase().as_str()) {
                    parent = p.parent();
                    continue;
                }
            }
        }
        break;
    }
    if let Some(p) = parent {
        if let Some(fname) = p.file_name().and_then(|s| s.to_str()) {
            let trimmed = fname.trim();
            if trimmed.len() > 2 && !trimmed.eq_ignore_ascii_case("desktop") {
                return clean_display_name(trimmed);
            }
        }
    }
    target
        .file_stem()
        .and_then(|s| s.to_str())
        .map(clean_display_name)
        .unwrap_or_default()
}

/// Clean up noisy folder/file names (e.g. "Cyberpunk_2077 [v2.1]" -> "Cyberpunk 2077").
pub fn clean_display_name(raw: &str) -> String {
    let mut s = raw.trim().to_string();
    // Strip trailing bracketed release tags like [v1.2], (GOG), (Steam)
    for (open, close) in [('[', ']'), ('(', ')')] {
        while let (Some(a), Some(b)) = (s.rfind(open), s.rfind(close)) {
            if b > a && b + 1 == s.len() {
                let inside = s[a + 1..b].to_ascii_lowercase();
                if inside.contains("gog")
                    || inside.contains("steam")
                    || inside.contains("epic")
                    || inside.contains("repack")
                    || inside.contains("fitgirl")
                    || inside.contains("dodi")
                    || inside.contains("crack")
                    || inside.contains("portable")
                    || inside.contains("v0")
                    || inside.contains("v1")
                    || inside.contains("v2")
                    || inside.contains("build")
                    || inside.contains("x64")
                    || inside.contains("win64")
                    || inside.contains("uwp")
                {
                    s.truncate(a);
                    s = s.trim_end().to_string();
                    continue;
                }
            }
            break;
        }
    }
    // Replace underscores with spaces if there are no spaces already
    if !s.contains(' ') && s.contains('_') {
        s = s.replace('_', " ");
    }
    // Collapse multiple spaces
    let collapsed: String = s.split_whitespace().collect::<Vec<_>>().join(" ");
    collapsed
}

/// Extract a Steam app ID from a Steam `.url` shortcut (`URL=steam://rungameid/1091500`).
fn parse_url_file(path: &Path) -> (Option<u32>, Option<String>) {
    let Ok(text) = fs::read_to_string(path) else {
        return (None, None);
    };
    let mut app_id = None;
    for line in text.lines() {
        let trimmed = line.trim();
        if let Some(rest) = trimmed
            .strip_prefix("URL=")
            .or_else(|| trimmed.strip_prefix("url="))
        {
            let lower = rest.to_ascii_lowercase();
            if let Some(idx) = lower.find("rungameid/") {
                let digits: String = rest[idx + "rungameid/".len()..]
                    .chars()
                    .take_while(|c| c.is_ascii_digit())
                    .collect();
                if let Ok(id) = digits.parse::<u32>() {
                    app_id = Some(id);
                }
            }
        }
    }
    let name = path
        .file_stem()
        .and_then(|s| s.to_str())
        .map(clean_display_name)
        .filter(|s| !s.is_empty());
    (app_id, name)
}

/// Minimal pure-Rust MS-SHLLINK (.lnk) target path / description extractor.
fn parse_lnk_target(path: &Path) -> Option<PathBuf> {
    let data = fs::read(path).ok()?;
    if data.len() < 76 {
        return None;
    }
    // HeaderSize must be 0x4C (76)
    let hdr_size = u32::from_le_bytes(data[0..4].try_into().ok()?);
    if hdr_size != 0x4C {
        return None;
    }
    let flags = u32::from_le_bytes(data[20..24].try_into().ok()?);
    let has_idlist = (flags & 0x01) != 0;
    let has_linkinfo = (flags & 0x02) != 0;

    let mut offset = 76usize;
    if has_idlist {
        if offset + 2 > data.len() {
            return None;
        }
        let idlist_size = u16::from_le_bytes(data[offset..offset + 2].try_into().ok()?) as usize;
        offset = offset.checked_add(2 + idlist_size)?;
    }

    if has_linkinfo && offset + 28 <= data.len() {
        let li_size = u32::from_le_bytes(data[offset..offset + 4].try_into().ok()?) as usize;
        let li_hdr_size = u32::from_le_bytes(data[offset + 4..offset + 8].try_into().ok()?) as usize;
        let li_flags = u32::from_le_bytes(data[offset + 8..offset + 12].try_into().ok()?);
        if (li_flags & 0x01) != 0 && offset + li_size <= data.len() {
            // Try Unicode LocalBasePathOffsetUnicode first if header >= 0x24
            if li_hdr_size >= 0x24 && offset + 32 <= data.len() {
                let u_off = u32::from_le_bytes(data[offset + 28..offset + 32].try_into().ok()?) as usize;
                if u_off > 0 && offset + u_off < data.len() {
                    let slice = &data[offset + u_off..offset + li_size];
                    let u16s: Vec<u16> = slice
                        .chunks_exact(2)
                        .map(|c| u16::from_le_bytes([c[0], c[1]]))
                        .take_while(|&w| w != 0)
                        .collect();
                    if !u16s.is_empty() {
                        let s = String::from_utf16_lossy(&u16s);
                        if !s.is_empty() {
                            return Some(PathBuf::from(s));
                        }
                    }
                }
            }
            // Fallback to ANSI LocalBasePathOffset
            let a_off = u32::from_le_bytes(data[offset + 16..offset + 20].try_into().ok()?) as usize;
            if a_off > 0 && offset + a_off < offset + li_size {
                let slice = &data[offset + a_off..offset + li_size];
                let end = slice.iter().position(|&b| b == 0).unwrap_or(slice.len());
                let s = String::from_utf8_lossy(&slice[..end]).into_owned();
                if !s.is_empty() {
                    return Some(PathBuf::from(s));
                }
            }
        }
    }
    None
}

/// Extract a game name (and optional Steam AppID) from a dropped file, shortcut, or folder.
pub fn extract_game_from_path(path: &Path) -> Option<ExtractedGame> {
    let shortcut_path = path.to_string_lossy().into_owned();
    let ext = path
        .extension()
        .and_then(|s| s.to_str())
        .map(|s| s.to_ascii_lowercase())
        .unwrap_or_default();

    if ext == "url" {
        let (steam_app_id, name_opt) = parse_url_file(path);
        let name = name_opt?;
        return Some(ExtractedGame {
            name,
            shortcut_path,
            steam_app_id,
        });
    }

    if ext == "lnk" {
        // Shortcut filename itself is usually the cleanest human-readable title (e.g. "Cyberpunk 2077.lnk")
        let stem = path
            .file_stem()
            .and_then(|s| s.to_str())
            .map(clean_display_name)
            .unwrap_or_default();
        let name = if stem.len() > 2 && !stem.eq_ignore_ascii_case("shortcut") {
            stem
        } else if let Some(target) = parse_lnk_target(path) {
            name_from_target(&target)
        } else {
            stem
        };
        if name.is_empty() {
            return None;
        }
        return Some(ExtractedGame {
            name,
            shortcut_path,
            steam_app_id: None,
        });
    }

    if ext == "exe" {
        let name = name_from_target(path);
        if name.is_empty() {
            return None;
        }
        return Some(ExtractedGame {
            name,
            shortcut_path,
            steam_app_id: None,
        });
    }

    if path.is_dir() {
        let name = path
            .file_name()
            .and_then(|s| s.to_str())
            .map(clean_display_name)
            .unwrap_or_default();
        if name.is_empty() {
            return None;
        }
        return Some(ExtractedGame {
            name,
            shortcut_path,
            steam_app_id: None,
        });
    }

    // Any other file with a recognizable name (e.g. ROM, .iso, .desktop, .bat, .cmd)
    let stem = path
        .file_stem()
        .and_then(|s| s.to_str())
        .map(clean_display_name)
        .unwrap_or_default();
    if stem.len() >= 2 {
        return Some(ExtractedGame {
            name: stem,
            shortcut_path,
            steam_app_id: None,
        });
    }

    None
}

/// Generate a filesystem-safe game ID matching Python Motiv2's convention.
pub fn generate_game_id(name: &str) -> String {
    let safe: String = name
        .to_ascii_lowercase()
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() { c } else { '_' })
        .collect();
    // Collapse repeated underscores cleanly? Keep Motiv2's exact behavior for existing IDs,
    // except trim leading/trailing underscores if needed.
    safe.chars().take(50).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cleans_noisy_game_names() {
        assert_eq!(clean_display_name("Cyberpunk_2077"), "Cyberpunk 2077");
        assert_eq!(clean_display_name("Hades II (GOG)"), "Hades II");
        assert_eq!(clean_display_name("Elden Ring [v1.12] [FitGirl]"), "Elden Ring");
        assert_eq!(clean_display_name("  Hollow   Knight  "), "Hollow Knight");
    }

    #[test]
    fn walks_up_past_binary_folders() {
        let p = Path::new(r"D:\Games\Cyberpunk 2077\bin\x64\Cyberpunk2077.exe");
        assert_eq!(name_from_target(p), "Cyberpunk 2077");

        let p2 = Path::new(r"D:\Games\Elden Ring\Game\eldenring.exe");
        assert_eq!(name_from_target(p2), "Elden Ring");
    }

    #[test]
    fn generates_compatible_game_ids() {
        assert_eq!(generate_game_id("Hades II"), "hades_ii");
        assert_eq!(generate_game_id("Cyberpunk 2077"), "cyberpunk_2077");
        assert_eq!(generate_game_id("Elden Ring"), "elden_ring");
    }
}

