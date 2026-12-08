"""Capture backends and auto-selection."""

from __future__ import annotations

import logging
import sys

from .base import CaptureError, CaptureSource, Frame

log = logging.getLogger("screenbridge.capture")

__all__ = ["CaptureError", "CaptureSource", "Frame", "create_source"]


def create_source(cfg, pointer=None) -> CaptureSource:
    """Build (and open) the configured capture source.

    'auto' tries DRM/KMS first (captures what the game renders), then fbdev.
    It never silently falls back to the synthetic source on Linux; on other
    OSes (development machines) auto means synthetic.
    """
    backend = cfg.get("capture", "backend").lower()
    if backend == "auto" and not sys.platform.startswith("linux"):
        log.warning("not running on Linux: using the synthetic test source")
        backend = "synthetic"

    order = ["drm", "fbdev"] if backend == "auto" else [backend]
    errors = []
    for name in order:
        src = _build(name, cfg, pointer)
        try:
            src.open()
            src.grab()  # prove it works before committing to it
            log.info("capture backend: %s %s", name, src.describe())
            return src
        except Exception as e:  # noqa: BLE001 - report and try the next one
            errors.append(f"{name}: {e}")
            log.warning("capture backend %s unavailable: %s", name, e)
            try:
                src.close()
            except Exception:
                pass
    raise CaptureError("no capture backend works -> " + " | ".join(errors))


def _build(name: str, cfg, pointer) -> CaptureSource:
    if name == "drm":
        from .drm import DrmCapture
        return DrmCapture(cfg.get("capture", "drm_device"))
    if name == "fbdev":
        from .fbdev import FbdevCapture
        return FbdevCapture(cfg.get("capture", "fb_device"))
    if name == "synthetic":
        from .synthetic import SyntheticCapture
        return SyntheticCapture(pointer=pointer)
    raise CaptureError(f"unknown capture backend '{name}'")
