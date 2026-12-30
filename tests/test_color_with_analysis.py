"""Color checks as part of Analyze all, on the shown page, and after trim-all."""
import time

import pymupdf

from test_color_scan_ondemand import _pdf, _settle, _wait_known


def _until(qapp, cond, timeout=60.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return bool(cond())


def _spy(monkeypatch):
    from krop import workpool
    calls = []
    real = workpool.color_scan_pages

    def spy(path, pages, *a, **k):
        calls.append(list(pages))
        return real(path, pages, *a, **k)
    monkeypatch.setattr(workpool, "color_scan_pages", spy)
    return calls


def test_analyze_all_checks_colors_and_shares_results(qapp, tmp_path, monkeypatch):
    from krop.mainwindow import MainWindow
    calls = _spy(monkeypatch)
    src = _pdf(tmp_path / "a.pdf", 8, lambda i: i in (3, 6))
    w = MainWindow()
    try:
        w.openFile(src, False)
        assert _wait_known(w, qapp, 0)
        _settle(qapp, 0.5)
        panel = w.analysisPanel
        panel.analyzeAllButton.click()
        assert _until(qapp, lambda: panel._manual_done)
        assert set(w._toblack_inspect) == set(range(8))
        assert {i for i, v in w._toblack_inspect.items() if v} == {3, 6}
        flat = [p for c in calls for p in c]
        assert flat.count(0) == 1, "page checked on show was checked again"
        assert sorted(flat) == list(range(8))
        assert w.btnToBlackAll.isEnabled()
        assert not w.btnColorScan.isEnabled()       # every page known
    finally:
        w.close()
        qapp.processEvents()


def test_analyze_all_stop_and_resume_cover_color_checks(qapp, tmp_path, monkeypatch):
    from krop import workpool
    from krop.mainwindow import MainWindow
    real = workpool.color_scan_pages

    def slow(*a, **k):
        time.sleep(0.08)
        return real(*a, **k)
    monkeypatch.setattr(workpool, "color_scan_pages", slow)
    src = _pdf(tmp_path / "b.pdf", 30, lambda i: i % 4 == 0)
    w = MainWindow()
    try:
        w.openFile(src, False)
        panel = w.analysisPanel
        panel.analyzeAllButton.click()
        assert _until(qapp, lambda: len(w._toblack_inspect) >= 4)
        panel.analyzeAllButton.click()          # Stop
        _settle(qapp, 0.5)
        assert getattr(w, "_toblack_scan", None) is None
        kept = dict(w._toblack_inspect)
        assert 0 < len(kept) < 30
        assert not panel._manual_done
        _settle(qapp, 0.5)
        assert dict(w._toblack_inspect) == kept, "color checks went on after Stop"
        panel.analyzeAllButton.click()          # resume
        assert _until(qapp, lambda: panel._manual_done)
        assert set(w._toblack_inspect) == set(range(30))
    finally:
        w.close()
        qapp.processEvents()


def test_keep_white_after_analysis_can_recheck_everything(qapp, tmp_path):
    from krop.mainwindow import MainWindow
    src = _pdf(tmp_path / "c.pdf", 5, lambda i: i == 2)
    w = MainWindow()
    try:
        w.openFile(src, False)
        panel = w.analysisPanel
        panel.analyzeAllButton.click()
        assert _until(qapp, lambda: panel._manual_done)
        w.checkToBlackKeepWhite.setChecked(not w.checkToBlackKeepWhite.isChecked())
        qapp.processEvents()
        assert panel.analyzeAllButton.isEnabled()
        assert w.btnColorScan.isEnabled()
        panel.analyzeAllButton.click()
        _settle(qapp, 1.0)
        assert _until(qapp, lambda: panel._manual_done)
        assert set(w._toblack_inspect) == set(range(5))
    finally:
        w.close()
        qapp.processEvents()


def test_trim_all_pages_checks_every_visited_page(qapp, tmp_path, monkeypatch):
    from krop.mainwindow import MainWindow
    calls = _spy(monkeypatch)
    src = _pdf(tmp_path / "d.pdf", 6, lambda i: i in (1, 4))
    w = MainWindow()
    try:
        w.openFile(src, False)
        assert _wait_known(w, qapp, 0)
        w.ui.radioSelIndividual.setChecked(True)
        w.slotTrimMarginsEveryPage()
        # Reported finished: every page is checked already, no waiting.
        assert set(w._toblack_inspect) == set(range(6))
        assert {i for i, v in w._toblack_inspect.items() if v} == {1, 4}
        _settle(qapp, 0.6)
        flat = [p for c in calls for p in c]
        assert sorted(flat) == list(range(6)), flat
        # ctl trim commands use the same slots.
        from krop import control
        calls.clear()
        control._run_trim(w, {"scope": "every"}, copier=False)
        assert set(w._toblack_inspect) == set(range(6))
        assert calls == []                      # cached results reused
    finally:
        w.close()
        qapp.processEvents()


def test_trim_all_cancelled_keeps_checked_pages(qapp, tmp_path, monkeypatch):
    from krop.mainwindow import MainWindow
    from krop.qt import QProgressDialog
    src = _pdf(tmp_path / "e.pdf", 8, lambda i: i == 1)
    w = MainWindow()
    try:
        w.openFile(src, False)
        assert _wait_known(w, qapp, 0)
        w.ui.radioSelIndividual.setChecked(True)
        monkeypatch.setattr(QProgressDialog, "wasCanceled", lambda self: self.value() >= 3)
        w.slotTrimMarginsEveryPage()
        known = set(w._toblack_inspect)
        assert {0, 1, 2} <= known               # pages visited before the cancel
        assert len(known) < 8
    finally:
        w.close()
        qapp.processEvents()
