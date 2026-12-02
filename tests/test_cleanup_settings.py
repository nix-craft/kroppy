# -*- coding: utf-8 -*-
"""Cleanup settings persist, change the encode cache key, and live on the Advanced tab."""
from krop.cleanup import CleanupSettings, load_settings, save_settings, set_active, current_cleanup_key


def test_settings_roundtrip_through_qsettings(qapp):
    set_active(None)
    opts = CleanupSettings(
        despeckle=True, despeckle_size=7, fill=True, max_hole=20,
        surround=0.9, density=0.5, window=21, edges=False,
        edge_min_run=10, edge_max_notch=2, edge_bumps=False, edge_passes=3,
    )
    save_settings(opts)
    set_active(None)
    got = load_settings()
    assert got.despeckle is True
    assert got.despeckle_size == 7
    assert got.fill is True
    assert got.max_hole == 20
    assert abs(got.surround - 0.9) < 1e-6
    assert abs(got.density - 0.5) < 1e-6
    assert got.window == 21
    assert got.edges is False
    assert got.edge_min_run == 10
    assert got.edge_max_notch == 2
    assert got.edge_bumps is False
    assert got.edge_passes == 3


def test_cache_misses_when_cleanup_settings_change():
    from krop.pdfimage import remember, cached_encoded, _CACHE
    _CACHE.clear()
    a = CleanupSettings(fill=True, edges=False, despeckle=False, max_hole=16)
    b = CleanupSettings(fill=True, edges=False, despeckle=False, max_hole=32)
    set_active(a)
    remember("/tmp/cleanup-cache.pdf", 9, "jbig2",
             {"data": b"aaa", "cleanup_key": a.key(), "plane": None},
             {"id": "jbig2"})
    assert cached_encoded("/tmp/cleanup-cache.pdf", 9, "jbig2")["data"] == b"aaa"
    set_active(b)
    assert cached_encoded("/tmp/cleanup-cache.pdf", 9, "jbig2") is None
    set_active(a)
    assert cached_encoded("/tmp/cleanup-cache.pdf", 9, "jbig2")["data"] == b"aaa"


def test_cleanup_group_is_on_advanced_tab_and_saves(window, qapp):
    w = window
    qapp.processEvents()
    group = getattr(w, "cleanupGroup", None)
    assert group is not None
    assert w.ui.tabAdvanced.findChild(type(group), "groupCleanup") is group
    w.checkCleanupFill.setChecked(False)
    w.checkCleanupEdges.setChecked(False)
    w.checkCleanupDespeckle.setChecked(True)
    w.spinCleanupDespeckle.setValue(9)
    qapp.processEvents()
    set_active(None)
    got = load_settings()
    assert got.despeckle is True
    assert got.despeckle_size == 9
    assert got.fill is False
    assert got.edges is False
