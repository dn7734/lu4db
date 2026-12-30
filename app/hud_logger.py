"""
Shared Diagnostic Logger, Crash Hooks & Thread Stack Dumper for LU4 Black HUD & Sync Server.

Creates rotating logs under `app/logs/` (`hud.log`, `server.log`, `hud_fault.log`, `server_fault.log`)
and captures uncaught Python, Tkinter, threading, and native C/Tcl faulthandler tracebacks.
"""

import faulthandler
import logging
from logging.handlers import RotatingFileHandler
import os
import sys
import threading
import traceback
from typing import Any, Dict, IO


APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOGS_DIR = os.path.join(APP_DIR, "logs")
os.makedirs(LOGS_DIR, exist_ok=True)

_LOG_FORMAT = "%(asctime)s.%(msecs)03d | %(levelname)-7s | %(threadName)-14s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_FAULT_FILES: Dict[str, IO[str]] = {}
_LOGGERS_LOCK = threading.Lock()


def get_app_logger(name: str, filename: str, level: int = logging.INFO) -> logging.Logger:
    """Return a configured rotating file logger inside `app/logs/` without duplicate handlers."""
    os.makedirs(LOGS_DIR, exist_ok=True)
    log_path = os.path.abspath(os.path.join(LOGS_DIR, filename))
    with _LOGGERS_LOCK:
        logger = logging.getLogger(name)
        logger.setLevel(level)
        logger.propagate = False
        already_attached = any(
            isinstance(h, RotatingFileHandler) and os.path.abspath(getattr(h, "baseFilename", "")) == log_path
            for h in logger.handlers
        )
        if not already_attached:
            handler = RotatingFileHandler(
                log_path,
                maxBytes=2 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            handler.setFormatter(logging.Formatter(_LOG_FORMAT, datefmt=_DATE_FORMAT))
            handler.setLevel(level)
            logger.addHandler(handler)
        return logger


def format_all_thread_stacks() -> str:
    """Capture readable stack traces for every live Python thread in this process."""
    frames = sys._current_frames()
    threads_by_id = {t.ident: t for t in threading.enumerate()}
    parts = []
    for tid, frame in frames.items():
        t_obj = threads_by_id.get(tid)
        t_name = t_obj.name if t_obj else "UnknownThread"
        is_daemon = t_obj.daemon if t_obj else False
        stack_txt = "".join(traceback.format_stack(frame))
        parts.append(f"--- Thread {t_name} (ident={tid}, daemon={is_daemon}) ---\n{stack_txt}")
    return "\n".join(parts)


def install_crash_hooks(logger: logging.Logger, fault_filename: str, tk_root: Any = None) -> None:
    """
    Install faulthandler, sys.excepthook, threading.excepthook, and optional
    Tkinter `report_callback_exception` logging.
    """
    os.makedirs(LOGS_DIR, exist_ok=True)
    fault_path = os.path.abspath(os.path.join(LOGS_DIR, fault_filename))
    with _LOGGERS_LOCK:
        if fault_path not in _FAULT_FILES:
            fh = open(fault_path, "a", encoding="utf-8")
            _FAULT_FILES[fault_path] = fh
            try:
                faulthandler.enable(file=fh, all_threads=True)
            except Exception as exc:
                logger.warning("Failed to enable faulthandler: %s", exc)

    orig_sys_hook = sys.excepthook

    def _sys_excepthook(exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        logger.error("Uncaught exception in %s", threading.current_thread().name, exc_info=(exc_type, exc_val, exc_tb))
        if orig_sys_hook:
            orig_sys_hook(exc_type, exc_val, exc_tb)

    sys.excepthook = _sys_excepthook

    orig_threading_hook = getattr(threading, "excepthook", None)

    def _threading_excepthook(args: Any) -> None:
        t_name = getattr(getattr(args, "thread", None), "name", "WorkerThread")
        logger.error(
            "Uncaught thread exception in %s",
            t_name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )
        if orig_threading_hook:
            orig_threading_hook(args)

    if hasattr(threading, "excepthook"):
        threading.excepthook = _threading_excepthook  # type: ignore[assignment]

    if tk_root is not None:
        def _tk_callback_exc(exc: Any, val: Any, tb: Any) -> None:
            logger.error("Tkinter callback exception", exc_info=(exc, val, tb))

        tk_root.report_callback_exception = _tk_callback_exc
