# -*- coding: utf-8 -*-
"""Native in-memory WinRT OCR & fast mss screen capture for LU4 Black HUD.

Eliminates PowerShell subprocess spawns (win_ocr.ps1) and 20+ MB disk BMP
writes on every scan tick by converting PIL images to WinRT SoftwareBitmap
in RAM and grabbing screen regions via thread-local mss (Desktop Duplication /
GDI BitBlt).
"""

from __future__ import annotations

import asyncio
import atexit
import glob
import logging
import os
import threading
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageGrab

_LOG = logging.getLogger("lu4_hud")

_HAS_MSS = False
try:
    import mss  # type: ignore

    _HAS_MSS = True
except Exception:
    mss = None  # type: ignore

_WINRT_BACKEND: Optional[str] = None
_OcrEngine: Any = None
_SoftwareBitmap: Any = None
_BitmapPixelFormat: Any = None
_BitmapAlphaMode: Any = None
_DataWriter: Any = None
_Language: Any = None

try:
    from winrt.windows.graphics.imaging import (  # type: ignore
        BitmapAlphaMode as _WinrtAlphaMode,
        BitmapPixelFormat as _WinrtPixelFormat,
        SoftwareBitmap as _WinrtSoftwareBitmap,
    )
    from winrt.windows.media.ocr import OcrEngine as _WinrtOcrEngine  # type: ignore
    from winrt.windows.storage.streams import DataWriter as _WinrtDataWriter  # type: ignore

    try:
        from winrt.windows.globalization import Language as _WinrtLanguage  # type: ignore
    except Exception:
        _WinrtLanguage = None  # type: ignore

    _WINRT_BACKEND = "winrt"
    _OcrEngine = _WinrtOcrEngine
    _SoftwareBitmap = _WinrtSoftwareBitmap
    _BitmapPixelFormat = _WinrtPixelFormat
    _BitmapAlphaMode = _WinrtAlphaMode
    _DataWriter = _WinrtDataWriter
    _Language = _WinrtLanguage
except Exception:
    try:
        from winsdk.windows.graphics.imaging import (  # type: ignore
            BitmapAlphaMode as _SdkAlphaMode,
            BitmapPixelFormat as _SdkPixelFormat,
            SoftwareBitmap as _SdkSoftwareBitmap,
        )
        from winsdk.windows.media.ocr import OcrEngine as _SdkOcrEngine  # type: ignore
        from winsdk.windows.storage.streams import DataWriter as _SdkDataWriter  # type: ignore

        try:
            from winsdk.windows.globalization import Language as _SdkLanguage  # type: ignore
        except Exception:
            _SdkLanguage = None  # type: ignore

        _WINRT_BACKEND = "winsdk"
        _OcrEngine = _SdkOcrEngine
        _SoftwareBitmap = _SdkSoftwareBitmap
        _BitmapPixelFormat = _SdkPixelFormat
        _BitmapAlphaMode = _SdkAlphaMode
        _DataWriter = _SdkDataWriter
        _Language = _SdkLanguage
    except Exception:
        _WINRT_BACKEND = None


_ENGINE_LOCK = threading.Lock()
_CACHED_ENGINE: Any = None
_ENGINE_INIT_TRIED = False
_ASYNC_LOCK = threading.Lock()
_OCR_LOOP: Optional[asyncio.AbstractEventLoop] = None
_MSS_LOCAL = threading.local()


def is_native_winrt_available() -> bool:
    """Return True when a Python WinRT OcrEngine binding is loaded."""
    return _WINRT_BACKEND is not None and _OcrEngine is not None and _SoftwareBitmap is not None


def backend_name() -> str:
    """Return active backend name ('winrt', 'winsdk', or 'none')."""
    return _WINRT_BACKEND or "none"


def _get_ocr_engine() -> Any:
    """Create and cache a single WinRT OcrEngine instance."""
    global _CACHED_ENGINE, _ENGINE_INIT_TRIED
    with _ENGINE_LOCK:
        if _CACHED_ENGINE is not None:
            return _CACHED_ENGINE
        if _ENGINE_INIT_TRIED or not is_native_winrt_available():
            return None
        _ENGINE_INIT_TRIED = True
        try:
            eng = None
            if _Language is not None:
                try:
                    lang = _Language("en-US")
                    eng = _OcrEngine.try_create_from_language(lang)
                except Exception:
                    eng = None
            if eng is None:
                eng = _OcrEngine.try_create_from_user_profile_languages()
            _CACHED_ENGINE = eng
            if _CACHED_ENGINE is not None:
                _LOG.info("[OCR_NATIVE] Initialized %s OcrEngine", _WINRT_BACKEND)
            else:
                _LOG.warning("[OCR_NATIVE] OcrEngine.try_create_from_user_profile_languages returned None")
        except Exception as exc:
            _LOG.warning("[OCR_NATIVE] Failed to initialize OcrEngine: %s", exc)
            _CACHED_ENGINE = None
        return _CACHED_ENGINE


def _await_winrt(async_op: Any) -> Any:
    """Execute a WinRT IAsyncOperation on a reusable dedicated event loop."""
    global _OCR_LOOP

    async def _runner(op: Any) -> Any:
        return await op

    with _ASYNC_LOCK:
        if _OCR_LOOP is None or _OCR_LOOP.is_closed():
            _OCR_LOOP = asyncio.new_event_loop()
        return _OCR_LOOP.run_until_complete(_runner(async_op))


def _pil_to_software_bitmap(pil_image: Image.Image) -> Any:
    """Convert a PIL Image into a WinRT BGRA8 SoftwareBitmap completely in memory."""
    rgba = pil_image if pil_image.mode == "RGBA" else pil_image.convert("RGBA")
    width, height = rgba.size
    if width <= 0 or height <= 0:
        raise ValueError(f"Empty image dimensions: {width}x{height}")

    bgra_bytes = rgba.tobytes("raw", "BGRA")
    writer = _DataWriter()
    writer.write_bytes(bgra_bytes)
    ibuf = writer.detach_buffer()

    create_copy = getattr(_SoftwareBitmap, "create_copy_from_buffer", None)
    if callable(create_copy):
        try:
            return create_copy(
                ibuf,
                _BitmapPixelFormat.BGRA8,
                width,
                height,
                _BitmapAlphaMode.PREMULTIPLIED,
            )
        except TypeError:
            pass

    sb = _SoftwareBitmap(
        _BitmapPixelFormat.BGRA8,
        width,
        height,
        _BitmapAlphaMode.PREMULTIPLIED,
    )
    sb.copy_from_buffer(ibuf)
    return sb


def run_in_memory_ocr(
    pil_image: Optional[Image.Image],
    with_boxes: bool = False,
) -> Tuple[List[str], List[Dict[str, Any]], str, int]:
    """Run Windows Media OCR directly in RAM without temporary BMP files.

    Returns ``(lines, boxes, err_msg, exit_code)`` matching the legacy
    ``_run_persistent_ocr_boxes`` signature.
    """
    if pil_image is None:
        return ([], [], "Empty image", 1)
    if not is_native_winrt_available():
        return ([], [], "Native WinRT OCR binding unavailable", 1)

    engine = _get_ocr_engine()
    if engine is None:
        return ([], [], "No Windows OCR recognizer language available", 2)

    sb = None
    try:
        sb = _pil_to_software_bitmap(pil_image)
        ocr_result = _await_winrt(engine.recognize_async(sb))
        lines: List[str] = []
        boxes: List[Dict[str, Any]] = []
        if ocr_result is not None:
            for line in getattr(ocr_result, "lines", ()) or ():
                line_text = str(getattr(line, "text", "") or "").strip()
                if line_text:
                    lines.append(line_text)
                if with_boxes:
                    for word in getattr(line, "words", ()) or ():
                        word_text = str(getattr(word, "text", "") or "")
                        if not word_text:
                            continue
                        rect = getattr(word, "bounding_rect", None)
                        if rect is None:
                            continue
                        boxes.append({
                            "x": int(round(float(getattr(rect, "x", 0.0)))),
                            "y": int(round(float(getattr(rect, "y", 0.0)))),
                            "w": int(round(float(getattr(rect, "width", 0.0)))),
                            "h": int(round(float(getattr(rect, "height", 0.0)))),
                            "text": word_text,
                        })
        return (lines, boxes, "", 0)
    except Exception as exc:
        return ([], [], str(exc), 1)
    finally:
        if sb is not None:
            try:
                sb.close()
            except Exception:
                pass


def shutdown_native_ocr() -> None:
    """Release cached WinRT OcrEngine and close event loop before interpreter exit."""
    global _CACHED_ENGINE, _ENGINE_INIT_TRIED, _OCR_LOOP
    with _ASYNC_LOCK:
        if _OCR_LOOP is not None:
            try:
                if not _OCR_LOOP.is_closed():
                    _OCR_LOOP.close()
            except Exception:
                pass
            _OCR_LOOP = None
    with _ENGINE_LOCK:
        _CACHED_ENGINE = None
        _ENGINE_INIT_TRIED = False


atexit.register(shutdown_native_ocr)


def grab_bbox_fast(bbox: Tuple[int, int, int, int]) -> Image.Image:
    """Capture screen bounding box ``(left, top, right, bottom)`` via mss, falling back to ImageGrab."""
    left, top, right, bottom = int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])
    width = right - left
    height = bottom - top
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid capture bbox: {bbox}")

    if _HAS_MSS and mss is not None:
        try:
            with mss.mss() as sct:
                raw = sct.grab({"left": left, "top": top, "width": width, "height": height})
                return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        except Exception:
            pass

    return ImageGrab.grab(bbox=(left, top, right, bottom))


def cleanup_legacy_ocr_bmps(app_dir: str) -> int:
    """Best-effort cleanup of old leftover OCR BMP files in ``app_dir``."""
    removed = 0
    for pattern in (
        "last_capture*.bmp",
        "last_broker*.bmp",
        "last_chat*.bmp",
        "last_spoil*.bmp",
    ):
        for path in glob.glob(os.path.join(app_dir, pattern)):
            try:
                os.remove(path)
                removed += 1
            except OSError:
                pass
    return removed
