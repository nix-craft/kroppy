# -*- coding: utf-8 -*-
"""Cleanup action buttons: enablement, scope, results, and tooltips."""
import os

from krop.cleanup import (
    HINT_NEED_ONEBIT, HINT_NEED_STEPS, format_action_results,
    is_bilevel_target, image_target, bilevel_work_target,
)


def test_is_bilevel_target_and_format():
    assert is_bilevel_target("jbig2")
    assert is_bilevel_target("1bpp")
    assert is_bilevel_target("ccitt")
    assert not is_bilevel_target("keep", {"filter_name": "DCT"})
    assert is_bilevel_target("keep", {"filter_name": "CCITTFaxDecode"})
    assert is_bilevel_target("keep", {"filter_name": "JBIG2Decode"})
    assert not is_bilevel_target("jpeg")
    assert image_target({"chosen_target": "jbig2", "target": "keep"}) == "jbig2"
    assert image_target({"xref": 3, "target": "keep"}, {"3": "1bpp"}) == "1bpp"
    assert bilevel_work_target({"filter_name": "JBIG2Decode"}, "keep") == "jbig2"
    assert bilevel_work_target({"filter_name": "CCITT"}, "keep") == "1bpp"
    text = format_action_results(
        "page",
        [{"page": 1, "xref": 20, "despeckled": 2, "filled": 4, "straightened": 1, "ms": 15}],
        [{"page": 1, "xref": 21}],
        20,
    )
    assert "Cleaned 1 image (this page)" in text
    assert "page 1 xref 20" in text
    assert "despeckled=2" in text
    assert "filled=4" in text
    assert "straightened=1" in text
    assert "total  despeckled=2  filled=4  straightened=1" in text
    assert "skipped 1 image (not 1-bit)" in text


def _macos_or_fusion(qapp):
    from krop.qt import QStyleFactory
    keys = list(QStyleFactory.keys())
    chosen = None
    for candidate in ("macos", "macintosh", "mac", "fusion"):
        for key in keys:
            if key.lower() == candidate:
                chosen = key
                break
        if chosen is not None:
            break
    assert chosen is not None, "neither macos nor Fusion is available: %s" % keys
    style = QStyleFactory.create(chosen)
    qapp.setStyle(style)
    return chosen


def _mapped_rect(widget, origin):
    rect = widget.rect()
    rect.moveTopLeft(widget.mapTo(origin, rect.topLeft()))
    return rect


def _show_advanced(w, qapp):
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
    hint = w.sizeHint()
    w.resize(max(int(hint.width() or 0), 1), max(int(hint.height() or 0), 1))
    w.show()
    qapp.processEvents()
    return group


def _image(page, xref, chosen, filt="Flate"):
    return {
        "xref": xref, "page": page, "pages": [page], "share_key": "x%s" % xref,
        "detail": "xref %s" % xref, "target": chosen, "chosen_target": chosen,
        "recommended_target": chosen, "bytes": 2000, "filter_name": filt,
        "candidates": [
            {"id": "keep", "label": "keep", "over": False, "est_bytes": 2000},
            {"id": "jbig2", "label": "jbig2", "over": False, "unmeasured": True},
            {"id": "1bpp", "label": "1bpp", "over": False, "unmeasured": True},
        ],
        "scan": "full",
    }


def _add_page(panel, page, images):
    panel._queue_ladder = lambda im: None
    panel.add_page({
        "page": page, "label": "PAGE", "target": images[0].get("chosen_target") if images else "keep",
        "scan": "full", "images": images, "image_count": len(images),
        "blocker_count": 0, "image_bytes": 2000 * len(images),
        "image_est": 2000 * len(images), "savings_pct": 0,
    })


def test_cleanup_buttons_disabled_hint_and_enable_after_1bit(qapp):
    import os
    from krop.mainwindow import MainWindow

    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    _macos_or_fusion(qapp)
    w = MainWindow()
    qapp.processEvents()
    group = _show_advanced(w, qapp)
    assert w.btnCleanupPage.isEnabled() is False
    assert w.btnCleanupAll.isEnabled() is False
    # Defaults in tests have every cleanup step off.
    assert HINT_NEED_STEPS in (w.labelCleanupHint.text() or "")
    assert w.labelCleanupHint.isVisible()
    assert HINT_NEED_STEPS.split(",")[0][:20] in (w.btnCleanupPage.toolTip() or "") or "turn on" in (w.btnCleanupPage.toolTip() or "").lower()

    w.checkCleanupFill.setChecked(True)
    qapp.processEvents()
    assert w.btnCleanupPage.isEnabled() is False
    assert w.btnCleanupAll.isEnabled() is False
    assert HINT_NEED_ONEBIT in (w.labelCleanupHint.text() or "")
    assert "1-bit" in (w.btnCleanupPage.toolTip() or "")
    assert "1-bit" in (w.btnCleanupAll.toolTip() or "")

    panel = w.analysisPanel
    _add_page(panel, 1, [_image(1, 20, "jbig2", "JBIG2Decode")])
    w._sync_cleanup_actions()
    qapp.processEvents()
    assert w.btnCleanupPage.isEnabled() is True
    assert w.btnCleanupAll.isEnabled() is True
    assert not w.labelCleanupHint.isVisible() or not (w.labelCleanupHint.text() or "").strip()
    w.close()
    qapp.processEvents()


def test_cleanup_this_page_and_all_pages_and_results(qapp):
    import os
    from krop.mainwindow import MainWindow

    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    _macos_or_fusion(qapp)
    w = MainWindow()
    qapp.processEvents()
    _show_advanced(w, qapp)
    w.checkCleanupFill.setChecked(True)
    panel = w.analysisPanel
    color = _image(1, 11, "keep", "DCT")
    bit1 = _image(1, 20, "jbig2", "JBIG2Decode")
    bit2 = _image(2, 30, "1bpp", "CCITTFaxDecode")
    _add_page(panel, 1, [color, bit1])
    _add_page(panel, 2, [bit2])
    try:
        w.viewer.currentPageIndex = 0
    except Exception:
        pass
    w._sync_cleanup_actions()
    qapp.processEvents()
    # Page 1 has a 1-bit image and a color image; page 2 is 1-bit.
    assert w.btnCleanupPage.isEnabled() is True
    assert w.btnCleanupAll.isEnabled() is True

    seen = []

    def runner(im, tid):
        seen.append((int(im.get("page")), int(im.get("xref")), tid))
        return {"despeckled": 1, "filled": 2, "straightened": 3, "ms": 10}

    w._cleanup_action_runner = runner
    w.btnCleanupPage.click()
    qapp.processEvents()
    assert seen == [(1, 20, "jbig2")], seen
    # Color page 1 xref 11 must not have been switched.
    assert color.get("chosen_target") == "keep"
    text = w.textCleanupResults.toPlainText()
    assert "page 1 xref 20" in text
    assert "despeckled=1" in text
    assert "filled=2" in text
    assert "straightened=3" in text
    assert "skipped 1 image (not 1-bit)" in text
    assert "xref 30" not in text

    seen[:] = []
    w.btnCleanupAll.click()
    qapp.processEvents()
    assert seen == [(1, 20, "jbig2"), (2, 30, "1bpp")], seen
    assert color.get("chosen_target") == "keep"
    text = w.textCleanupResults.toPlainText()
    assert "page 1 xref 20" in text
    assert "page 2 xref 30" in text
    assert "skipped 1 image (not 1-bit)" in text
    assert "Cleaned 2 images (all pages)" in text
    w.close()
    qapp.processEvents()


def test_cleanup_action_layout_and_tooltips(qapp):
    import os
    from krop.mainwindow import MainWindow
    from krop.qt import QWidget

    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    _macos_or_fusion(qapp)
    w = MainWindow()
    qapp.processEvents()
    group = _show_advanced(w, qapp)
    named = [
        w.btnCleanupPage, w.btnCleanupAll, w.labelCleanupHint,
        w.textCleanupResults, w.barCleanupProgress,
    ]
    for widget in named:
        tip = (widget.toolTip() or "").strip()
        assert tip, widget.objectName()
    assert w.btnCleanupPage.text() == "Clean up this page"
    assert w.btnCleanupAll.text() == "Clean up all pages"
    # Buttons and the Despeckle checkbox must not overlap once laid out.
    chk = w.checkCleanupDespeckle
    cr = _mapped_rect(chk, group)
    assert cr.width() >= int(chk.sizeHint().width())
    for widget in named:
        if not widget.isVisible():
            continue
        other = _mapped_rect(widget, group)
        if other.width() <= 0 or other.height() <= 0:
            continue
        assert not cr.intersects(other), (
            "Despeckle %s overlaps %s %s" % (cr, widget.objectName(), other))
    w.close()
    qapp.processEvents()
