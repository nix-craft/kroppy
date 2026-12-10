"""Analysis stays moving and honest after a failed preview; the table never clips."""
import pytest


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    from krop.mainwindow import MainWindow
    w = MainWindow()
    yield w
    try:
        w.analysisPanel.stop_workers(2000)
    except Exception:
        pass
    w.close()


def _cand(cid, est, **kw):
    cand = {"id": cid, "label": cid, "over": False, "est_bytes": est, "pending": False,
            "error_mae": 0.0}
    cand.update(kw)
    return cand


def _color_page(note=None):
    jpeg = _cand("jpeg-45", 500)
    if note:
        jpeg["note"] = note
    return {
        "page": 1, "scan": "full", "label": "COLOR", "target": "color",
        "images": [{
            "xref": 20, "page": 1, "bytes": 3000, "target": "keep",
            "chosen_target": "keep", "recommended_target": "keep",
            "share_key": "sha:a", "candidates": [jpeg, _cand("keep", 3000)],
        }],
        "image_count": 1, "blocker_count": 0, "blockers": [],
    }


def test_format_active_work_lists_every_busy_page():
    from krop.analyzepanel import format_active_work
    items = [("measuring", 8), ("measuring", 6), ("first pass", 9), ("measuring", 7)]
    assert format_active_work(items) == "measuring p7, p8, p9 \u00b7 first pass p10"
    assert format_active_work([]) == ""
    assert format_active_work([("scanning", 4), ("measuring", 6)]) == "scanning p5 \u00b7 measuring p7"


def test_scheduler_reports_all_running_workers():
    from krop.scheduler import Scheduler
    sched = Scheduler(workers=4)
    sched.configure(12, 0)
    sched.set_running(3, 6, token="w1", activity="measuring")
    sched.set_running(3, 7, token="w2", activity="measuring")
    sched.set_running(3, 9, token="w3", activity="first pass")
    assert sorted(sched.active_work()) == [("first pass", 9), ("measuring", 6), ("measuring", 7)]
    sched.clear_running("w2")
    assert ("measuring", 7) not in sched.active_work()
    sched.clear_running()
    assert sched.active_work() == []


def test_status_line_names_every_active_page(window, qapp):
    panel = window.analysisPanel
    panel.stop_workers(2000)
    panel.begin(12)
    panel._scheduler.set_running(3, 6, token="w1", activity="measuring")
    panel._scheduler.set_running(3, 7, token="w2", activity="measuring")
    panel._scheduler.set_running(3, 9, token="w3", activity="first pass")
    panel._refresh_progress()
    text = panel.summary.text()
    assert "measuring p7, p8" in text
    assert "first pass p10" in text


def test_failed_preview_does_not_leave_page_unfinished(window, qapp):
    """The last measurement arrived through a failed preview and 'keep' stayed chosen."""
    panel = window.analysisPanel
    panel.stop_workers(2000)
    panel.begin(1)
    panel.add_page(_color_page(note="failed: preview was not drawn"))
    panel._scheduler.mark_scanned(0, "full")
    panel._choices["sha:a"] = "keep"
    panel._choices["20"] = "keep"
    panel._fail_p0({"kind": "preview", "xref": 20, "target": "jpeg-45", "token": None},
                   RuntimeError("preview was not drawn"))
    qapp.processEvents()
    im = panel._pages[1]["images"][0]
    assert im["chosen_target"] == "jpeg-45"
    assert panel._page_is_complete(panel._pages[1])
    assert panel.page_status_text(1) != "\u23f3 analyzing"
    assert panel._finalized is True


def test_failed_preview_releases_urgent_claim(window, qapp):
    panel = window.analysisPanel
    panel.stop_workers(2000)
    panel.begin(1)
    panel.add_page(_color_page())
    panel._urgent = (20, "jpeg-45", 7)
    panel._scheduler.set_urgent(20, "jpeg-45")
    panel._fail_p0({"kind": "preview", "xref": 20, "target": "jpeg-45", "token": 7},
                   RuntimeError("preview was not drawn"))
    assert panel._urgent is None
    assert panel._scheduler.urgent is None


def test_manual_pick_is_not_overridden_by_settle(window, qapp):
    panel = window.analysisPanel
    panel.stop_workers(2000)
    panel.begin(1)
    panel.add_page(_color_page())
    panel._manual_xrefs.add(20)
    panel._choices["sha:a"] = "keep"
    panel._choices["20"] = "keep"
    panel._settle_choices()
    assert panel._pages[1]["images"][0]["chosen_target"] == "keep"


def test_page_size_status_columns_fit_their_text(window, qapp):
    from krop.analyzepanel import STATUS_COL, _STATUS_LABELS
    panel = window.analysisPanel
    panel.resize(420, 640)
    panel.show()
    qapp.processEvents()
    panel.begin(120)
    page = _color_page()
    page["image_bytes"] = 1942800
    page["image_est"] = 22000
    page["savings_pct"] = 98.9
    panel.add_page(page)
    panel._scheduler.mark_scanned(0, "full")
    panel._refresh_page_status()
    qapp.processEvents()
    tree = panel.tree
    fm = tree.fontMetrics()

    def need(col, text, extra=0):
        try:
            w = fm.horizontalAdvance(text)
        except AttributeError:
            w = fm.width(text)
        return w + extra

    # Three-digit page numbers plus the expand arrow.
    assert tree.columnWidth(0) >= need(0, "120", tree.indentation())
    assert tree.columnWidth(5) >= need(5, tree.topLevelItem(0).text(5))
    widest = max(need(STATUS_COL, t) for t in _STATUS_LABELS.values())
    assert tree.columnWidth(STATUS_COL) >= widest
    # No column is narrower than its own longest text or header, so a narrow
    # panel scrolls sideways instead of clipping.
    for col, floor in panel._content_minimums().items():
        assert tree.columnWidth(col) >= floor, col
    # Dragging the Page column narrower snaps back to its content width.
    tree.header().resizeSection(0, 4)
    qapp.processEvents()
    assert tree.columnWidth(0) >= need(0, "120", tree.indentation())


def test_needed_width_covers_column_minimums(window, qapp):
    """needed_width is the column floors plus tree and dock chrome, not a fixed pixel size."""
    panel = window.analysisPanel
    panel.stop_workers(2000)
    # Do not show the main window here. A dock event during show previously
    # raised in a PyQt slot and aborted the process.
    panel.begin(120)
    page = _color_page()
    page["image_bytes"] = 1942800
    page["image_est"] = 22000
    page["savings_pct"] = 98.9
    panel.add_page(page)
    panel._scheduler.mark_scanned(0, "full")
    panel._refresh_page_status()
    qapp.processEvents()
    floors = panel._content_minimums()
    need = panel.needed_width()
    assert need >= sum(floors.values())
    assert panel._tree_and_dock_chrome() >= 0
    for col, floor in floors.items():
        assert panel.tree.columnWidth(col) >= floor, col


def test_big_tree_whole_tree_passes_are_throttled(window, qapp, monkeypatch):
    """On big files a page result must not refit every row (O(rows^2) froze the window)."""
    import time
    import krop.analyzepanel as ap
    panel = window.analysisPanel
    monkeypatch.setattr(ap, "BIG_TREE_ROWS", 0)
    calls = []
    for _ in range(20):
        panel._throttled("probe", lambda: calls.append(1), delay_ms=150)
    assert len(calls) == 1
    deadline = time.monotonic() + 2.0
    while len(calls) < 2 and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert len(calls) == 2
    monkeypatch.setattr(ap, "BIG_TREE_ROWS", 10 ** 9)
    panel._throttled("probe", lambda: calls.append(1))
    assert len(calls) == 3
