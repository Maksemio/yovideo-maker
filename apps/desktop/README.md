# Desktop shell (Tauri 2) — packaging step

The Python backend + web UI in this repo already run standalone
(`studio serve`, http://127.0.0.1:8765). The Tauri shell wraps them into a
single macOS `.app`: Rust shell spawns the Python sidecar (bundled via a
pinned `uv`-managed venv or PyInstaller), supervises/restarts it, and loads
the same SPA in the system WebView.

Scaffold files are intentionally minimal until the backend API stabilises:

- `src-tauri/tauri.conf.json` — window/product config template
- `src-tauri/src/main.rs` — placeholder entry (sidecar spawn goes here)

Build it once Phases 3–7 land (OAuth needs the shell's Keychain/deep-link
hooks anyway):

```bash
cargo install tauri-cli   # or: npm i -D @tauri-apps/cli
# then, from apps/desktop: tauri build
```

Until then, `studio serve` is the supported way to run the app locally.
Do not distribute a `.app` built without signing/notarisation — macOS users
will (correctly) be warned, and OAuth redirect handling needs a stable scheme.
