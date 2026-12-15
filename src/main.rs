#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod app;
mod designs;
mod dpi_fix;
mod library;
mod models;
mod preview_window;
mod scraper;
mod textures;

use app::MotivApp;
use egui::ViewportBuilder;

fn main() -> eframe::Result<()> {
    let options = eframe::NativeOptions {
        viewport: ViewportBuilder::default()
            .with_title("Motiv")
            .with_inner_size([1380.0, 840.0])
            .with_min_inner_size([720.0, 480.0])
            .with_drag_and_drop(true),
        ..Default::default()
    };

    eframe::run_native(
        "Motiv",
        options,
        Box::new(|cc| Ok(Box::new(MotivApp::new(cc)))),
    )
}
