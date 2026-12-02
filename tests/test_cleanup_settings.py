# -*- coding: utf-8 -*-
"""Cleanup settings persist, stay off the encode cache key, and live on the Advanced tab."""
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


def test_plain_encode_cache_ignores_cleanup_settings():
    """A 1-bit encode is reused when cleanup settings change; cleanup is not in the key."""
    from krop.pdfimage import remember, cached_encoded, _CACHE, clear_applied_cleanup
    _CACHE.clear()
    clear_applied_cleanup()
    a = CleanupSettings(fill=True, edges=False, despeckle=False, max_hole=16)
    b = CleanupSettings(fill=True, edges=False, despeckle=False, max_hole=32)
    set_active(a)
    remember("/tmp/cleanup-cache.pdf", 9, "jbig2",
             {"data": b"aaa", "plane": None},
             {"id": "jbig2"})
    assert cached_encoded("/tmp/cleanup-cache.pdf", 9, "jbig2")["data"] == b"aaa"
    set_active(b)
    assert cached_encoded("/tmp/cleanup-cache.pdf", 9, "jbig2")["data"] == b"aaa"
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


def _mapped_rect(widget, origin):
    rect = widget.rect()
    rect.moveTopLeft(widget.mapTo(origin, rect.topLeft()))
    return rect


def _cleanup_test_style(qapp):
    """Prefer the macOS style that squeezed the old Despeckle row, else Fusion."""
    from krop.qt import QStyleFactory
    keys = list(QStyleFactory.keys())
    chosen = None
    for candidate in ("macos", "macintosh", "mac"):
        for key in keys:
            if key.lower() == candidate:
                chosen = key
                break
        if chosen is not None:
            break
    if chosen is None:
        for key in keys:
            if key.lower() == "fusion":
                chosen = key
                break
    assert chosen is not None, "neither macos nor Fusion is available: %s" % keys
    style = QStyleFactory.create(chosen)
    assert style is not None, "could not create style %r" % chosen
    qapp.setStyle(style)
    return chosen


def test_despeckle_row_does_not_overlap_and_cleanup_has_tooltips(qapp):
    """The Despeckle checkbox is full-width and does not overlap any other widget,
    and every Cleanup control and label has a tooltip.

    Must run on the offscreen Qt platform, never a visible window. The style is
    macOS when available, otherwise Fusion, so a right-aligned label column
    cannot hide a squeezed checkbox the way the default offscreen style could.
    """
    import os
    from krop.mainwindow import MainWindow
    from krop.qt import QWidget

    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen", (
        "this layout test must run with QT_QPA_PLATFORM=offscreen, not a visible window")
    style_name = _cleanup_test_style(qapp)
    w = MainWindow()
    qapp.processEvents()
    tabs = getattr(w.ui, "tabWidget", None)
    if tabs is not None:
        page = w.ui.tabAdvanced
        while page is not None and tabs.indexOf(page) < 0:
            page = page.parentWidget()
            if page is w:
                page = None
                break
        if page is not None:
            tabs.setCurrentWidget(page)
    qapp.processEvents()
    group = w.cleanupGroup
    assert group is not None
    hint = w.sizeHint()
    w.resize(max(int(hint.width() or 0), 1), max(int(hint.height() or 0), 1))
    # Realize the layout on the offscreen surface only.
    w.show()
    qapp.processEvents()

    chk = w.checkCleanupDespeckle
    spin = w.spinCleanupDespeckle
    label = group.findChild(QWidget, "cleanupLabelDespeckleSize")
    assert label is not None
    cr = _mapped_rect(chk, group)
    sr = _mapped_rect(spin, group)
    assert cr.height() > 0 and sr.height() > 0, "Cleanup row was not laid out: %s %s" % (cr, sr)
    assert cr.width() >= int(chk.sizeHint().width()), (
        "Despeckle checkbox width %s is narrower than its size hint %s (style %s)"
        % (cr.width(), chk.sizeHint().width(), style_name))
    for other in group.findChildren(QWidget):
        if other is chk:
            continue
        if chk.isAncestorOf(other) or other.isAncestorOf(chk):
            continue
        other_rect = _mapped_rect(other, group)
        if other_rect.width() <= 0 or other_rect.height() <= 0:
            continue
        assert not cr.intersects(other_rect), (
            "Despeckle checkbox %s overlaps %s %s"
            % (cr, other.objectName() or other.__class__.__name__, other_rect))

    missing = []
    for widget in getattr(w, "_cleanup_tip_widgets", []) or []:
        tip = (widget.toolTip() or "").strip()
        name = widget.objectName() or widget.__class__.__name__
        if hasattr(widget, "text"):
            try:
                name = name or str(widget.text())
            except Exception:
                pass
        if not tip:
            missing.append(name)
    assert missing == []
    # Group, four checkboxes, seven spins, and seven field labels (including Speck size).
    assert len(getattr(w, "_cleanup_tip_widgets", []) or []) >= 1 + 4 + 7 + 7
    w.close()
    qapp.processEvents()
