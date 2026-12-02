# -*- coding: utf-8 -*-
"""Cleanup is applied only by the action buttons, not by 1-bit encode or Save."""
import numpy as np

from krop.cleanup import CleanupSettings, set_active
from krop.pdfimage import (
    _CACHE, cached_encoded, clear_applied_cleanup, drop_applied_cleanup,
    get_applied_cleanup, remember, set_applied_cleanup,
)


def setup_function(_fn):
    _CACHE.clear()
    clear_applied_cleanup()
    set_active(None)


def teardown_function(_fn):
    _CACHE.clear()
    clear_applied_cleanup()
    set_active(None)


def test_encode_bilevel_does_not_follow_active_settings():
    from krop.desky import encode_bilevel
    # A red/black block would be rewritten if cleanup ran; we only care that
    # auto settings do not change the encode relative to cleanup=None.
    arr = np.zeros((32, 32, 3), dtype=np.uint8)
    arr[:16, :16] = 255
    opts = CleanupSettings(despeckle=False, fill=True, edges=True, edge_passes=2)
    set_active(opts)
    plain = encode_bilevel(arr, prefer_jbig2=True)
    set_active(None)
    off = encode_bilevel(arr, prefer_jbig2=True, cleanup=None)
    assert plain is not None and off is not None
    assert plain.get("cleanup") is None
    assert off.get("cleanup") is None
    assert plain["data"] == off["data"]
    # An explicit cleanup= still runs, for the action buttons.
    cleaned = encode_bilevel(arr, prefer_jbig2=True, cleanup=opts)
    assert cleaned is not None
    assert cleaned.get("cleanup") is not None


def test_applied_cleanup_overrides_plain_cache_until_dropped():
    path = "/tmp/cleanup-applied.pdf"
    remember(path, 5, "jbig2", {"data": b"plain", "plane": None}, {"id": "jbig2"})
    assert cached_encoded(path, 5, "jbig2")["data"] == b"plain"
    set_applied_cleanup(path, 5, {
        "target": "jbig2",
        "encoded": {"data": b"cleaned", "plane": None},
        "opts": CleanupSettings(fill=True, edges=False, despeckle=False),
    })
    assert cached_encoded(path, 5, "jbig2")["data"] == b"cleaned"
    assert cached_encoded(path, 5, "jbig2", applied=False)["data"] == b"plain"
    rec = drop_applied_cleanup(path, 5)
    assert rec["encoded"]["data"] == b"cleaned"
    assert get_applied_cleanup(path, 5) is None
    assert cached_encoded(path, 5, "jbig2")["data"] == b"plain"


def test_target_change_drops_applied_and_notes_results(qapp):
    import os
    from krop.mainwindow import MainWindow

    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    w = MainWindow()
    qapp.processEvents()
    path = "/tmp/cleanup-applied-ui.pdf"
    panel = w.analysisPanel
    panel._path = path
    set_applied_cleanup(path, 20, {
        "target": "jbig2",
        "encoded": {"data": b"cleaned"},
        "opts": CleanupSettings(fill=True, edges=False),
    })
    w.fileName = path
    panel._choose(20, "", "gray-8", source="user")
    qapp.processEvents()
    assert get_applied_cleanup(path, 20) is None
    text = (w.textCleanupResults.toPlainText() or "") + (w.labelCleanupHint.text() or "")
    assert "xref 20" in text
    assert "cleared" in text.lower() or "changed" in text.lower()
    w.close()
    qapp.processEvents()
