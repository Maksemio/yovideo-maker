// Placeholder entry point. The real shell spawns and supervises the Python
// sidecar (`studio serve`), loads the SPA, and wires Keychain + deep links
// for YouTube OAuth. See ../README.md — packaging lands after Phases 3-7.
fn main() {
    tauri::Builder::default()
        .run(tauri::generate_context!())
        .expect("error while running Autonomous YouTube Studio");
}
