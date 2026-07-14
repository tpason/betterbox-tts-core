"""Shared stdout/logging setup for pipeline workers and Ollama CLI scripts."""
from __future__ import annotations

import builtins
import logging
import sys

_PRINT_PATCHED = False


def enable_line_buffered_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(line_buffering=True)
            except Exception:
                pass


def patch_print_flush() -> None:
    global _PRINT_PATCHED
    if _PRINT_PATCHED:
        return
    _orig_print = builtins.print

    def _flush_print(*args, **kwargs):
        kwargs.setdefault("flush", True)
        return _orig_print(*args, **kwargs)

    builtins.print = _flush_print
    _PRINT_PATCHED = True


def configure_pipeline_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    if root.handlers:
        root.setLevel(level)
        return
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def setup_pipeline_io(*, log_level: int = logging.INFO) -> None:
    enable_line_buffered_stdio()
    patch_print_flush()
    configure_pipeline_logging(log_level)
