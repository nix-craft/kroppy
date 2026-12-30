"""Analysis is manual: closed dock by default, and only Analyze all starts it."""
import os
import shutil
import time

from conftest import DATA


def _pump(qapp, seconds=0.5):
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)


def _until(qapp, cond, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return bool(cond())


def _other(tmp_path, name):
    p = tmp_path / name
    shutil.copy(os.path.join(DATA, "scanlike.pdf"), p)
    return str(p)


def test_analysis_closed_on_launch_even_if_saved_open(qapp, tmp_path, monkeypatch):
    from krop.qt import QSettings
    from krop.mainwindow import MainWindow
    QSettings().setValue("Window/Analysis", "true")
    w = MainWindow()
    try:
        w.show()
        _pump(qapp)
        assert not w.analysisPanel.isVisible()
        assert not w.actionAnalysis.isChecked()
    finally:
        w.close()
        QSettings().setValue("Window/Analysis", "false")


def test_opening_dock_does_not_start_analysis_but_analyze_all_does(window, scan, tmp_path, qapp):
    w = window
    w.show()
    _pump(qapp, 0.1)
    panel = w.analysisPanel
    assert panel.analyzeAllButton.text() == "Analyze all"
    assert panel.analyzeAllButton.toolTip()

    w.openFile(scan, False)
    _pump(qapp)
    assert not w.analysisPanel.isVisible()
    assert w._analysis_job is None

    # Opening the dock shows the not-analyzed state and starts nothing.
    w.actionAnalysis.setChecked(True)
    _pump(qapp, 0.8)
    assert panel.isVisible()
    assert w._analysis_job is None
    assert not panel._manual_started
    # The panel lists every page as not analyzed, without analyzing.
    assert panel.tree.topLevelItemCount() == w.viewer.numPages()
    assert {panel.tree.topLevelItem(i).text(6)
            for i in range(panel.tree.topLevelItemCount())} == {"not analyzed"}
    assert "Not analyzed" in panel.summary.text()

    # Page changes do not start analysis either.
    if w.viewer.numPages() > 1:
        w.viewer.currentPageIndex = 1
        _pump(qapp, 0.5)
    assert w._analysis_job is None
    assert not panel._manual_started

    # Analyze all starts it and turns into a Stop progress button.
    panel.analyzeAllButton.click()
    assert panel._manual_running
    assert panel.analyzeAllButton.text().startswith("Stop")
    assert _until(qapp, lambda: panel._manual_started and panel.tree.topLevelItemCount() > 0)
    assert _until(qapp, lambda: len(panel._pages or {}) > 0)
    pages_before = dict(panel._scheduler.scanned)

    # Closing and reopening the dock keeps the results.
    w.actionAnalysis.setChecked(False)
    _pump(qapp, 0.1)
    w.actionAnalysis.setChecked(True)
    _pump(qapp, 0.3)
    assert panel.tree.topLevelItemCount() > 0
    assert panel._scheduler.scanned == pages_before or len(panel._scheduler.scanned) >= len(pages_before)

    # Loading another file closes the dock, clears results, and runs no analysis.
    w.openFile(_other(tmp_path, "second.pdf"), False)
    _pump(qapp, 0.5)
    assert not panel.isVisible()
    assert w._analysis_job is None
    assert not panel._manual_started
    assert panel.tree.topLevelItemCount() == 0
    assert panel.analyzeAllButton.text() == "Analyze all"


def test_stop_keeps_finished_pages_and_resume_continues(window, scan, qapp):
    w = window
    w.show()
    w.openFile(scan, False)
    w.actionAnalysis.setChecked(True)
    panel = w.analysisPanel
    panel.analyzeAllButton.click()
    assert _until(qapp, lambda: panel._manual_started)
    _pump(qapp, 0.3)
    panel.analyzeAllButton.click()  # stop
    assert not panel._manual_running
    assert panel.analyzeAllButton.text() == "Analyze all"
    rows = panel.tree.topLevelItemCount()
    _pump(qapp, 1.0)  # scans already running may finish; nothing new starts
    kept = dict(panel._scheduler.scanned)
    _pump(qapp, 1.0)
    # Nothing new is scanned while stopped.
    assert dict(panel._scheduler.scanned) == kept
    assert not [j for j in panel._scheduler.jobs.values() if j.get("kind") == "page"]
    panel.analyzeAllButton.click()  # resume
    assert panel._manual_running
    assert panel.tree.topLevelItemCount() == rows
    for page, mode in kept.items():
        assert panel._scheduler.scanned.get(page) == mode
    assert _until(qapp, lambda: panel._manual_done or not panel._manual_running, 30)


def test_queued_and_analyzing_rows_get_distinct_backgrounds(window, qapp):
    from krop.qt import QColor, Qt
    panel = window.analysisPanel
    panel.begin(3)
    rows = [panel.tree.topLevelItem(i) for i in range(3)]
    panel._set_page_status(rows[0], "queued")
    panel._set_page_status(rows[1], "analyzing")
    panel._set_page_status(rows[2], "done")
    q = rows[0].background(0).color()
    a = rows[1].background(0).color()
    assert q.isValid() and a.isValid()
    assert q.name() != a.name()
    assert rows[0].background(1).color().name() == q.name()
    done = rows[2].background(0)
    assert done.style() == (Qt.BrushStyle.NoBrush if hasattr(Qt, "BrushStyle") else Qt.NoBrush)
    # Tinted rows get dark text; a finished row goes back to its status color.
    assert rows[0].foreground(0).color().name() == "#1a1a1a"
    assert rows[1].foreground(1).color().name() == "#1a1a1a"
    assert rows[2].foreground(1).color().name() != "#1a1a1a"


def test_first_pass_is_queued_while_running_and_untinted_when_stopped(window, qapp):
    from krop.qt import Qt
    panel = window.analysisPanel
    panel.begin(2)
    row = panel.tree.topLevelItem(0)
    panel._manual_running = True
    panel._set_page_status(row, "first_pass")
    queued = panel.tree.topLevelItem(1)
    panel._set_page_status(queued, "queued")
    assert row.background(0).color().name() == queued.background(0).color().name() == "#ede4fa"
    panel._manual_running = False
    panel._set_page_status(row, "first_pass")
    nobrush = Qt.BrushStyle.NoBrush if hasattr(Qt, "BrushStyle") else Qt.NoBrush
    assert row.background(0).style() == nobrush
    assert row.foreground(1).color().name() != "#1a1a1a"


def test_stop_drops_queued_ladder_measures_but_keeps_requested_ones(window, qapp):
    panel = window.analysisPanel
    panel.stop_workers(2000)
    panel.begin(2)
    sched = panel._scheduler
    sched.add(("measure", 10, "gray-4"), {"kind": "measure", "xref": 10, "target": "gray-4", "page": 1, "lane": "extra"})
    sched.add(("measure", 11, "gray-4"), {"kind": "measure", "xref": 11, "target": "gray-4", "page": 1, "lane": "choice"})
    sched.add(("measure", 12, "gray-8"), {"kind": "measure", "xref": 12, "target": "gray-8", "page": 1, "lane": "choice", "bulk": True})
    panel.analyzeAllButton.click()  # running -> stop
    assert not panel._manual_running
    assert not sched.has_job(("measure", 10, "gray-4"))
    assert sched.has_job(("measure", 11, "gray-4"))
    assert sched.has_job(("measure", 12, "gray-8"))
    assert panel.analyzeAllButton.text() == "Analyze all"
