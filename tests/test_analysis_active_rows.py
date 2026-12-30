"""Active Analysis rows stay clearly marked through every stage of their work."""
import os
import time

from test_color_scan_ondemand import _pdf, _settle


def _bg(panel, number):
    row = panel._row_for_page(number)
    brush = row.background(0)
    return brush.color().name() if brush.style() != _nobrush() else None


def _nobrush():
    from krop.qt import Qt
    return Qt.BrushStyle.NoBrush if hasattr(Qt, "BrushStyle") else Qt.NoBrush


def _cheap(number):
    return {
        "page": number, "scan": "cheap", "image_count": 1, "blocker_count": 0,
        "images": [{"xref": 10 + number, "page": number, "detail": "image",
                    "target": "keep", "chosen_target": "keep",
                    "recommended_target": "keep",
                    "candidates": [{"id": "keep", "label": "keep", "over": False}]}],
    }


def test_full_scan_after_first_pass_is_marked_active(window, qapp):
    from krop import analyzepanel as ap
    panel = window.analysisPanel
    panel.stop_workers(2000)
    panel.begin(4)
    sched = panel._scheduler
    sched.configure(4, 0)
    for n in (1, 2, 3, 4):
        panel.add_page(_cheap(n))
        sched.mark_scanned(n - 1, "cheap")
    panel._refresh_page_status_now()
    queued = ap._ROW_BACKGROUNDS["queued"].lower()
    active = ap._ROW_BACKGROUNDS["analyzing"].lower()
    assert [_bg(panel, n) for n in range(1, 5)] == [queued] * 4

    sched.set_running(3, 1, token="w1", activity="scanning")
    sched.set_running(3, 2, token="w2", activity="scanning")
    # The periodic check notices newly started work without a page result.
    end = time.monotonic() + 2
    while time.monotonic() < end and _bg(panel, 2) != active:
        qapp.processEvents()
        time.sleep(0.01)
    assert [_bg(panel, n) for n in range(1, 5)] == [queued, active, active, queued]
    row = panel._row_for_page(2)
    assert row.text(ap.STATUS_COL) == ap.STATUS_ANALYZING
    assert all(row.font(c).bold() for c in range(row.columnCount()))

    # Until the result reaches the panel, the page remains active.
    delivery = sched.finish_running("w1", 1, "scanning")
    panel._refresh_page_status_now()
    assert _bg(panel, 2) == active
    panel._on_work({
        "payload": {"kind": "page", "page": 1, "cheap": False, "gen": panel._ladder_gen},
        "result": {"page": 2, "scan": "full", "label": "BW", "target": "",
                   "images": [], "image_count": 0, "blocker_count": 0},
        "error": None, "_delivery": delivery,
    })
    panel._refresh_page_status_now()
    assert _bg(panel, 2) is None
    assert panel.page_status_text(2) == ap.STATUS_DONE
    assert not panel._row_for_page(2).font(0).bold()

    sched.clear_running()
    panel.stop_manual_analysis()
    panel._refresh_page_status_now()
    assert all(_bg(panel, n) != active for n in range(1, 5))


def test_active_and_pending_color_checks_are_marked(qapp, tmp_path):
    from krop import textgroups
    from krop import analyzepanel as ap
    from krop.colorscan import ColorScan
    from krop.mainwindow import MainWindow

    w = MainWindow()
    try:
        w.openFile(_pdf(tmp_path / "c.pdf", 4, lambda i: False), False)
        _settle(qapp, 0.6)
        panel = w.analysisPanel
        panel.stop_workers(2000)
        textgroups.cancel_toblack_scan(w)

        # Before Analyze all, a color check marks its row and then restores it.
        panel.show_manual_state()
        active = ap._ROW_BACKGROUNDS["analyzing"].lower()
        queued = ap._ROW_BACKGROUNDS["queued"].lower()
        scan = ColorScan(w._toblack_gen, w.fileName, 4)
        w._toblack_scan = scan
        w._toblack_scan_state = "running"
        w._toblack_scan_kind = "shown"
        scan._active_pages = {3}
        panel._poll_activity()
        assert _bg(panel, 4) == active
        assert panel.page_status_text(4) == ap.STATUS_CHECKING_COLORS
        scan._active_pages = set()
        panel._poll_activity()
        assert _bg(panel, 4) is None
        assert panel.page_status_text(4) == "not analyzed"

        panel.begin(4)
        panel._scheduler.configure(4, 0)
        w._toblack_inspect = {0: 0}
        for n in (1, 2, 3):
            panel.add_page({"page": n, "scan": "full", "label": "BW", "target": "",
                            "images": [], "image_count": 0, "blocker_count": 0})
            panel._scheduler.mark_scanned(n - 1, "full")
        w._toblack_scan_kind = "analysis"
        scan._active_pages = {1}
        panel._refresh_page_status_now()
        assert _bg(panel, 1) is None
        assert panel.page_status_text(1) == ap.STATUS_DONE
        assert _bg(panel, 2) == active
        assert panel.page_status_text(2) == ap.STATUS_CHECKING_COLORS
        assert _bg(panel, 3) == queued
        assert panel.page_status_text(3) == ap.STATUS_WAITING_COLORS

        textgroups._on_color_chunk(w, w._toblack_gen, {1: 0})
        panel._refresh_page_status_now()
        assert _bg(panel, 2) is None
        assert panel.page_status_text(2) == ap.STATUS_DONE

        # Stopping clears the waiting indicator.
        w._color_by_analysis = True
        panel.stop_manual_analysis()
        scan._active_pages = {2}
        panel._refresh_page_status_now()
        assert _bg(panel, 3) is None
    finally:
        if hasattr(w, "_toblack_scan"):
            textgroups.cancel_toblack_scan(w)
        w.close()
        qapp.processEvents()


def test_active_row_stays_visible_when_selected(window, qapp, tmp_path):
    from krop.qt import QColor, QPalette
    from krop import analyzepanel as ap
    panel = window.analysisPanel
    panel.stop_workers(2000)
    panel.begin(3)
    panel._scheduler.configure(3, 0)
    tree = panel.tree
    window.resize(1600, 800)
    window.show()
    panel.setFloating(True)
    panel.resize(1000, 400)
    panel.show()
    qapp.processEvents()

    def luminance(color):
        values = []
        for v in (color.red(), color.green(), color.blue()):
            v /= 255.0
            values.append(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
        return 0.2126 * values[0] + 0.7152 * values[1] + 0.0722 * values[2]

    a = luminance(QColor(ap._ROW_BACKGROUNDS["analyzing"]))
    b = luminance(QColor(ap._ROW_TEXT))
    assert (max(a, b) + 0.05) / (min(a, b) + 0.05) >= 7

    for dark in (False, True):
        pal = QPalette(tree.palette())
        roles = QPalette.ColorRole if hasattr(QPalette, "ColorRole") else QPalette
        pal.setColor(roles.Base, QColor("#242424" if dark else "#FFFFFF"))
        pal.setColor(roles.Text, QColor("#FFFFFF" if dark else "#000000"))
        tree.setPalette(pal)
        rows = [panel._row_for_page(n) for n in (1, 2, 3)]
        panel._scheduler.set_running(3, 0, token="w1", activity="scanning")
        panel._scheduler.set_running(3, 1, token="w2", activity="scanning")
        panel._refresh_page_status_now()
        tree.setCurrentItem(rows[1])
        qapp.processEvents()
        image = tree.viewport().grab().toImage()
        for row in rows[:2]:
            rect = tree.visualItemRect(row)
            assert rect.isValid()
            # Sample near the right edge of a middle cell, away from the text.
            index = tree.indexFromItem(row, 3)
            cell = tree.visualRect(index)
            color = image.pixelColor(cell.right() - 3, cell.center().y())
            assert color.name() == ap._ROW_BACKGROUNDS["analyzing"].lower(), (
                dark, row.text(0), color.name())
        assert _bg(panel, 3) == ap._ROW_BACKGROUNDS["queued"].lower()
        output = os.environ.get("KROPPY_TEST_RENDER")
        if output:
            image.save(os.path.join(output, "active-%s.png" % ("dark" if dark else "light")))

    panel._scheduler.clear_running()
