# LU4 Black v2 — Native Tauri Overlay (Phase 3B)

Каркас нативного оверлею поверх **Tauri v2 (Rust)** для заміни Tkinter у наступній ітерації (Phase 3B), без доступу до пам'яті гри (тільки `WS_EX_TRANSPARENT | WS_EX_LAYERED`, `RegisterHotKey(F8)` та WinRT `OcrEngine` у RAM).

## Збірка (коли буде встановлено Rust Toolchain)

1. Встановити [rustup / MSVC Build Tools](https://rustup.rs/) та `npm i -g @tauri-apps/cli`.
2. Зібрати фронтенд `v2/frontend` (або окремий HUD view у `v2/overlay-tauri/dist`).
3. Запустити у `v2/overlay-tauri`:

```powershell
cargo tauri build
```

> На поточній машині `rustc` / `cargo` не встановлено, тому робочим негайним рішенням Phase 3A залишається Python HUD із нативним `winrt` + `mss` + SQLite WAL outbox (`app/winrt_ocr_native.py`, `app/v2_hud_client.py`).
