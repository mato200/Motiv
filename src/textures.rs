use egui::{ColorImage, TextureHandle, TextureOptions};
use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::thread;

const DECODER_THREADS: usize = 2;

struct DecodedImage {
    path: PathBuf,
    image: Option<ColorImage>,
}

/// Asynchronous image loader & GPU texture cache so decoding never stalls the 60fps UI thread.
pub struct TextureCache {
    textures: HashMap<PathBuf, TextureHandle>,
    in_flight: HashSet<PathBuf>,
    failed: HashSet<PathBuf>,
    req_tx: Sender<PathBuf>,
    res_rx: Receiver<DecodedImage>,
}

impl TextureCache {
    pub fn new(repaint_ctx: egui::Context) -> Self {
        let (req_tx, req_rx) = mpsc::channel::<PathBuf>();
        let (res_tx, res_rx) = mpsc::channel::<DecodedImage>();
        let shared_rx = Arc::new(Mutex::new(req_rx));

        for idx in 0..DECODER_THREADS {
            let rx = Arc::clone(&shared_rx);
            let tx = res_tx.clone();
            let ctx = repaint_ctx.clone();
            let _ = thread::Builder::new()
                .name(format!("motiv-imgdec-{idx}"))
                .spawn(move || loop {
                    let path = {
                        let guard = match rx.lock() {
                            Ok(g) => g,
                            Err(_) => return,
                        };
                        match guard.recv() {
                            Ok(p) => p,
                            Err(_) => return,
                        }
                    };
                    let decoded = decode_image(&path);
                    let _ = tx.send(DecodedImage {
                        path,
                        image: decoded,
                    });
                    ctx.request_repaint();
                });
        }

        Self {
            textures: HashMap::new(),
            in_flight: HashSet::new(),
            failed: HashSet::new(),
            req_tx,
            res_rx,
        }
    }

    /// Upload any freshly decoded images to GPU textures (call once per frame).
    pub fn poll(&mut self, ctx: &egui::Context) {
        // Upload at most 4 textures per frame so GPU upload never causes a frame hitch.
        for _ in 0..4 {
            let Ok(item) = self.res_rx.try_recv() else {
                break;
            };
            self.in_flight.remove(&item.path);
            if let Some(color_img) = item.image {
                let name = item.path.to_string_lossy().into_owned();
                let handle = ctx.load_texture(name, color_img, TextureOptions::LINEAR);
                self.textures.insert(item.path, handle);
            } else {
                self.failed.insert(item.path);
            }
        }
    }

    /// Fetch a cached texture or queue background decoding if not yet loaded.
    pub fn get_or_load(&mut self, path: &Path) -> Option<&TextureHandle> {
        if self.textures.contains_key(path) {
            return self.textures.get(path);
        }
        if !self.in_flight.contains(path) && !self.failed.contains(path) {
            let pb = path.to_path_buf();
            self.in_flight.insert(pb.clone());
            let _ = self.req_tx.send(pb);
        }
        None
    }

    /// Preload a path into GPU memory ahead of a carousel transition.
    pub fn prefetch(&mut self, path: &Path) {
        if !self.textures.contains_key(path)
            && !self.in_flight.contains(path)
            && !self.failed.contains(path)
        {
            let pb = path.to_path_buf();
            self.in_flight.insert(pb.clone());
            let _ = self.req_tx.send(pb);
        }
    }

    pub fn invalidate(&mut self, path: &Path) {
        self.textures.remove(path);
        self.in_flight.remove(path);
        self.failed.remove(path);
    }

    pub fn clear_failed(&mut self) {
        self.failed.clear();
    }
}

fn decode_image(path: &Path) -> Option<ColorImage> {
    let bytes = std::fs::read(path).ok()?;
    let img = image::load_from_memory(&bytes).ok()?;
    let rgba = img.to_rgba8();
    let size = [rgba.width() as usize, rgba.height() as usize];
    Some(ColorImage::from_rgba_unmultiplied(size, rgba.as_raw()))
}
