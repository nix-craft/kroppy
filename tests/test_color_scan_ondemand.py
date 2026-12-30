"""On-demand color scan: nothing on open, current page on the Advanced tab,
Scan colors button with Stop/progress, resume, and early Flatten all."""
import time

import pymupdf

from conftest import wait_color_scan


def _pdf(path, pages, colored):
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=300, height=400)
        if colored(i):
            page.draw_rect(pymupdf.Rect(20, 20, 120, 120), color=(1, 0, 0), fill=(0, 0, 1))
        else:
            page.insert_text((20, 60), "plain page %d" % i)
    doc.save(str(path))
    doc.close()
    return str(path)


def _show_tab(w, qapp, page):
    tabs = w.ui.tabWidget
    while page is not None and tabs.indexOf(page) < 0:
        page = page.parentWidget()
    tabs.setCurrentWidget(page)
    w.show()
    qapp.processEvents()


def _wait_known(w, qapp, idx, timeout=15):
    end = time.monotonic() + timeout
    while idx not in w._toblack_inspect and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.005)
    qapp.processEvents()
    return idx in w._toblack_inspect


def _settle(qapp, secs=0.3):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.005)


def test_open_does_not_scan_whole_file_and_shown_page_is_checked(qapp, tmp_path, monkeypatch):
    from krop import workpool
    from krop.mainwindow import MainWindow
    from krop.textgroups import advanced_tab_shown
    calls = []
    real = workpool.color_scan_pages

    def spy(path, pages, *a, **k):
        calls.append(list(pages))
        return real(path, pages, *a, **k)
    monkeypatch.setattr(workpool, "color_scan_pages", spy)
    src = _pdf(tmp_path / "a.pdf", 12, lambda i: i in (0, 5))
    w = MainWindow()
    try:
        tabs = w.ui.tabWidget
        basic = tabs.widget(0)
        _show_tab(w, qapp, basic)
        assert not advanced_tab_shown(w)
        w.openFile(src, False)
        # The shown page is checked shortly after it is drawn, on any tab.
        assert _wait_known(w, qapp, 0)
        _settle(qapp, 0.6)
        assert sorted(p for c in calls for p in c) == [0]
        assert w.btnToBlackPage.isEnabled()
        assert w.btnToBlackAll.isEnabled()          # page 0 is colored
        assert "found so far" in w.btnToBlackAll.toolTip()
        assert "1 of 12" in w.labelToBlackHint.text()

        # Page changes check the new page only, whatever tab is showing.
        w.viewer.currentPageIndex = 5
        assert _wait_known(w, qapp, 5)
        w.viewer.currentPageIndex = 7
        assert _wait_known(w, qapp, 7)
        _show_tab(w, qapp, w.ui.tabAdvanced)
        _settle(qapp, 0.6)
        assert sorted(p for c in calls for p in c) == [0, 5, 7]
        assert not w.btnToBlackPage.isEnabled()     # page 7 has no color
    finally:
        w.close()
        qapp.processEvents()


def test_fast_paging_checks_only_the_page_it_stops_on(qapp, tmp_path, monkeypatch):
    from krop import workpool
    from krop.mainwindow import MainWindow
    calls = []
    real = workpool.color_scan_pages

    def spy(path, pages, *a, **k):
        calls.append(list(pages))
        return real(path, pages, *a, **k)
    monkeypatch.setattr(workpool, "color_scan_pages", spy)
    src = _pdf(tmp_path / "f.pdf", 12, lambda i: i == 0)
    w = MainWindow()
    try:
        w.openFile(src, False)
        assert _wait_known(w, qapp, 0)
        calls.clear()
        for i in range(1, 9):
            w.viewer.currentPageIndex = i
            _settle(qapp, 0.03)
        assert _wait_known(w, qapp, 8)
        _settle(qapp, 0.6)
        assert sorted(p for c in calls for p in c) == [8]
    finally:
        w.close()
        qapp.processEvents()


def test_scan_button_stop_resume_and_progress(qapp, tmp_path, monkeypatch):
    from krop import workpool
    from krop.mainwindow import MainWindow
    real = workpool.color_scan_pages

    def slow(*a, **k):
        time.sleep(0.05)
        return real(*a, **k)
    monkeypatch.setattr(workpool, "color_scan_pages", slow)
    src = _pdf(tmp_path / "b.pdf", 40, lambda i: i % 3 == 0)
    w = MainWindow()
    try:
        w.openFile(src, False)
        qapp.processEvents()
        assert w.btnColorScan.text() == "Scan colors"
        w.btnColorScan.click()
        end = time.monotonic() + 10
        while len(w._toblack_inspect) < 3 and time.monotonic() < end:
            qapp.processEvents()
            time.sleep(0.005)
        assert w.btnColorScan.text().startswith("Stop  ")
        assert "/40" in w.btnColorScan.text()
        assert "qlineargradient" in w.btnColorScan.styleSheet()
        assert "rgba(66, 133, 244, 80)" in w.btnColorScan.styleSheet()
        assert not w._color_progress_box.isHidden()
        w.btnColorScan.click()                      # Stop
        qapp.processEvents()
        assert w._toblack_scan_state == "cancelled"
        kept = dict(w._toblack_inspect)
        assert 0 < len(kept) < 40
        assert w.btnColorScan.text() == "Scan colors"
        assert w.btnColorScan.styleSheet() == ""
        assert w._color_progress_box.isHidden()
        assert w.btnToBlackAll.isEnabled()

        seen = []
        scan_pages = workpool.color_scan_pages

        def rec(path, pages, *a, **k):
            seen.extend(pages)
            return scan_pages(path, pages, *a, **k)
        monkeypatch.setattr(workpool, "color_scan_pages", rec)
        w.btnColorScan.click()                      # resume
        assert wait_color_scan(w, qapp)
        assert w._toblack_scan_state == "done"
        assert not (set(seen) & set(kept)), "resume rescanned known pages"
        assert set(w._toblack_inspect) == set(range(40))
        for k, v in kept.items():
            assert w._toblack_inspect[k] == v
        assert w.btnColorScan.text() == "Scan colors"
        assert not w.btnColorScan.isEnabled()
        assert "found so far" not in w.btnToBlackAll.toolTip()
    finally:
        w.close()
        qapp.processEvents()


def test_flatten_all_after_early_stop_only_found_pages(qapp, tmp_path):
    from krop.mainwindow import MainWindow
    src = _pdf(tmp_path / "c.pdf", 6, lambda i: i in (0, 4))
    w = MainWindow()
    try:
        w.openFile(src, False)
        qapp.processEvents()
        # Pretend a stopped scan checked pages 0..2 only.
        w._toblack_inspect = {0: 3, 1: 0, 2: 0}
        w._toblack_scan_state = "cancelled"
        from krop.textgroups import sync_toblack_actions
        sync_toblack_actions(w)
        assert w.btnToBlackAll.isEnabled()
        w.btnToBlackAll.click()
        qapp.processEvents()
        patches = w.viewer._toblack_patches
        assert patches
        assert w._toblack_applied.get(0)
        assert 4 not in w._toblack_applied
    finally:
        w.close()
        qapp.processEvents()


def test_pool_wait_removed():
    import inspect
    from krop import colorscan
    src = inspect.getsource(colorscan.ColorScan._pool)
    assert "POOL_WAIT" not in src and "sleep" not in src
