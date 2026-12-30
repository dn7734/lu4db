//! LU4 Black v2 Native Overlay (Tauri v2 + Win32 + WinRT OCR)
//!
//! Anti-Cheat Compliance:
//!   - Purely passive external overlay + Win32 desktop capture + WinRT OcrEngine.
//!   - NEVER opens, injects, reads, or modifies any game process memory or handles.
//!   - F8 global hotkey triggers passive screen-capture + in-memory OCR only.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::Serialize;

#[cfg(windows)]
use windows::{
    Graphics::Imaging::{BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap},
    Media::Ocr::OcrEngine,
    Storage::Streams::{DataWriter, IBuffer},
    Win32::Foundation::HWND,
    Win32::UI::Input::KeyboardAndMouse::{RegisterHotKey, UnregisterHotKey, HOT_KEY_MODIFIERS, VK_F8},
    Win32::UI::WindowsAndMessaging::{
        GetWindowLongPtrW, SetWindowLongPtrW, GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TRANSPARENT,
    },
};

const HOTKEY_F8_SCAN: i32 = 0x4C55;

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct NativeOcrResult {
    lines: Vec<String>,
    ok: bool,
    error: Option<String>,
}

/// Toggle Win32 click-through (`WS_EX_TRANSPARENT | WS_EX_LAYERED`) on the HUD HWND.
#[tauri::command]
fn set_click_through(window: tauri::Window, enabled: bool) -> Result<bool, String> {
    #[cfg(windows)]
    {
        let raw_hwnd = window.hwnd().map_err(|e| e.to_string())?;
        let hwnd = HWND(raw_hwnd.0 as _);
        unsafe {
            let ex_style = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
            let next_style = if enabled {
                ex_style | (WS_EX_LAYERED.0 as isize) | (WS_EX_TRANSPARENT.0 as isize)
            } else {
                (ex_style | (WS_EX_LAYERED.0 as isize)) & !(WS_EX_TRANSPARENT.0 as isize)
            };
            SetWindowLongPtrW(hwnd, GWL_EXSTYLE, next_style);
        }
        return Ok(enabled);
    }
    #[cfg(not(windows))]
    {
        let _ = (window, enabled);
        Ok(false)
    }
}

/// Run in-memory WinRT OCR over raw BGRA8 pixel buffer without touching disk.
#[cfg(windows)]
fn recognize_bgra8_in_memory(bgra: &[u8], width: i32, height: i32) -> Result<Vec<String>, String> {
    if width <= 0 || height <= 0 || bgra.len() < (width as usize * height as usize * 4) {
        return Err("Invalid BGRA8 buffer dimensions".into());
    }
    let writer = DataWriter::new().map_err(|e| e.to_string())?;
    writer.WriteBytes(bgra).map_err(|e| e.to_string())?;
    let buf: IBuffer = writer.DetachBuffer().map_err(|e| e.to_string())?;
    let bitmap = SoftwareBitmap::CreateCopyFromBufferWithAlpha(
        &buf,
        BitmapPixelFormat::Bgra8,
        width,
        height,
        BitmapAlphaMode::Premultiplied,
    )
    .map_err(|e| e.to_string())?;

    let engine = OcrEngine::TryCreateFromUserProfileLanguages().map_err(|e| e.to_string())?;
    let res = engine
        .RecognizeAsync(&bitmap)
        .map_err(|e| e.to_string())?
        .get()
        .map_err(|e| e.to_string())?;

    let lines_view = res.Lines().map_err(|e| e.to_string())?;
    let mut out = Vec::with_capacity(lines_view.Size().unwrap_or(0) as usize);
    for i in 0..lines_view.Size().unwrap_or(0) {
        if let Ok(line) = lines_view.GetAt(i) {
            if let Ok(txt) = line.Text() {
                let s = txt.to_string_lossy();
                if !s.trim().is_empty() {
                    out.push(s);
                }
            }
        }
    }
    Ok(out)
}

#[tauri::command]
fn register_f8_hotkey(window: tauri::Window) -> Result<bool, String> {
    #[cfg(windows)]
    {
        let raw_hwnd = window.hwnd().map_err(|e| e.to_string())?;
        let hwnd = HWND(raw_hwnd.0 as _);
        unsafe {
            let _ = UnregisterHotKey(hwnd, HOTKEY_F8_SCAN);
            RegisterHotKey(hwnd, HOTKEY_F8_SCAN, HOT_KEY_MODIFIERS(0), VK_F8.0 as u32)
                .map_err(|e| format!("RegisterHotKey F8 failed: {e}"))?;
        }
        return Ok(true);
    }
    #[cfg(not(windows))]
    {
        let _ = window;
        Ok(false)
    }
}

#[tauri::command]
fn ocr_healthcheck() -> NativeOcrResult {
    #[cfg(windows)]
    {
        let blank = vec![0u8; 64 * 64 * 4];
        match recognize_bgra8_in_memory(&blank, 64, 64) {
            Ok(lines) => NativeOcrResult { lines, ok: true, error: None },
            Err(err) => NativeOcrResult { lines: vec![], ok: false, error: Some(err) },
        }
    }
    #[cfg(not(windows))]
    {
        NativeOcrResult {
            lines: vec![],
            ok: false,
            error: Some("Windows-only WinRT OCR".into()),
        }
    }
}

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            set_click_through,
            register_f8_hotkey,
            ocr_healthcheck,
        ])
        .run(tauri::generate_context!())
        .expect("Failed to start LU4 Black v2 Tauri HUD");
}
