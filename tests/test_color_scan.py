"""Background color (flatten-to-black) scan: open does not wait for it."""
import os
import time

import pymupdf
import pytest

from conftest import wait_color_scan


def _pdf(path, pages, colored=lambda i: i % 2 == 0, crop=None):
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=300, height=400)
        if colored(i):
            page.draw_rect(pymupdf.Rect(20, 20, 120, 120), color=(1, 0, 0), fill=(0, 0, 1))
        else:
            page.insert_text((20, 60), "plain page %d" % i)
        if crop:
            page.set_cropbox(pymupdf.Rect(*crop))
    doc.save(str(path))
    doc.close()
    return str(path)


def _collect(scan, qapp, timeout=30):
    got, progress, finished = {}, [], []
    scan.chunk_done.connect(lambda g, r: got.update(r))
    scan.progress.connect(lambda g, d, t: progress.append((d, t)))
    scan.finished.connect(lambda g, c, e: finished.append((g, c, e)))
    scan.start()
    end = time.monotonic() + timeout
    while not finished and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.005)
    qapp.processEvents()
    return got, progress, finished


def test_scan_order_focus_first():
    from krop.colorscan import scan_order, chunks
    order = scan_order(30, focus=10, near=2)
    assert order[:5] == [10, 9, 11, 8, 12]
    assert sorted(order) == list(range(30))
    assert order[5:9] == [13, 14, 15, 16]
    parts = chunks(order, 4)
    assert parts[0] == [10]
    assert sum(len(p) for p in parts) == 30
    assert scan_order(0) == []


def test_scan_counts_and_progress(qapp, tmp_path):
    from krop.colorscan import ColorScan
    from krop.toblack import inspect_pages
    src = _pdf(tmp_path / "c.pdf", 9)
    scan = ColorScan(1, src, 9, keep_white=True, focus=4, workers=1)
    got, progress, finished = _collect(scan, qapp)
    assert finished == [(1, False, None)]
    want = {i: int(st.get("changed") or 0)
            for i, st in inspect_pages(src)["pages"].items()}
    assert {i: n for i, n in got.items() if n} == {i: n for i, n in want.items() if n}
    assert set(got) == set(range(9))
    assert [d for d, _ in progress] == sorted(d for d, _ in progress)
    assert progress[-1] == (9, 9)
    assert progress[0][0] == 1          # the focus page comes back alone, first
    assert all(t == 9 for _, t in progress)


def test_scan_cancel(qapp, tmp_path, monkeypatch):
    from krop import workpool
    from krop.colorscan import ColorScan
    src = _pdf(tmp_path / "c.pdf", 40)
    real = workpool.color_scan_pages

    def slow(*a, **k):
        time.sleep(0.05)
        return real(*a, **k)
    monkeypatch.setattr(workpool, "color_scan_pages", slow)
    scan = ColorScan(3, src, 40, workers=1, chunk_size=1)
    seen = []
    scan.progress.connect(lambda g, d, t: (seen.append(d), d >= 2 and scan.cancel()))
    _got, _progress, finished = _collect(scan, qapp)
    assert finished and finished[0][0] == 3 and finished[0][1] is True
    assert scan.done < 40


def test_scan_in_pool_matches_thread(qapp, tmp_path, monkeypatch):
    from krop import workpool
    from krop.colorscan import ColorScan
    src = _pdf(tmp_path / "p.pdf", 12)
    one, _, fin1 = _collect(ColorScan(1, src, 12, workers=1), qapp)
    workpool.close_pool()
    try:
        workpool.warm_pool(2)
        pool, size = workpool.current_pool()
        assert pool is not None and size == 2
        two, prog, fin2 = _collect(ColorScan(2, src, 12, workers=2), qapp, timeout=60)
    finally:
        workpool.close_pool()
    assert fin1[0][1] is False and fin2 == [(2, False, None)]
    assert one == two
    assert prog[-1] == (12, 12)


def test_patched_rescan_counts_patched_pages(qapp, tmp_path):
    from krop.colorscan import ColorScan
    from krop.toblack import apply_flatten_to_doc
    src = _pdf(tmp_path / "f.pdf", 4, colored=lambda i: True)
    doc = pymupdf.open(src)
    _r, _t, patches = apply_flatten_to_doc(doc, pages=[1])
    doc.close()
    got, _, fin = _collect(ColorScan(1, src, 4, workers=1, patches=patches), qapp)
    assert fin[0][1] is False
    assert got[1] == 0 and got[0] > 0 and got[2] > 0


def _window(qapp):
    from krop.mainwindow import MainWindow
    w = MainWindow()
    return w


def test_window_stale_generation_dropped(qapp, tmp_path, monkeypatch):
    from krop import workpool
    from krop.textgroups import _on_color_chunk, _on_color_finished, refresh_toblack_inspect
    real = workpool.color_scan_pages

    def slow(*a, **k):
        time.sleep(0.02)
        return real(*a, **k)
    monkeypatch.setattr(workpool, "color_scan_pages", slow)
    src = _pdf(tmp_path / "w.pdf", 30)
    w = _window(qapp)
    try:
        w.openFile(src, False)
        refresh_toblack_inspect(w)          # Scan colors
        old_gen = w._toblack_gen
        old_scan = w._toblack_scan
        assert old_scan is not None and w._toblack_scan_state == "running"
        refresh_toblack_inspect(w)          # e.g. Keep white toggled
        assert old_scan.cancelled()
        assert w._toblack_gen != old_gen
        _on_color_chunk(w, old_gen, {29: 999})
        _on_color_finished(w, old_gen, False, None)
        assert w._toblack_inspect.get(29) != 999
        assert w._toblack_scan_state == "running"
        wait_color_scan(w, qapp)
        assert w._toblack_scan_state == "done"
        assert w._toblack_inspect[0] > 0 and w._toblack_inspect[1] == 0
        old_scan.wait(5)
    finally:
        w.close()
        qapp.processEvents()


def test_window_progress_hint_and_cancel(qapp, tmp_path, monkeypatch):
    from krop import workpool
    from krop.textgroups import _page_has_color, _any_color
    real = workpool.color_scan_pages

    def slow(*a, **k):
        time.sleep(0.03)
        return real(*a, **k)
    monkeypatch.setattr(workpool, "color_scan_pages", slow)
    src = _pdf(tmp_path / "h.pdf", 60)
    w = _window(qapp)
    try:
        w.openFile(src, False)
        w.btnColorScan.click()
        qapp.processEvents()
        assert w._color_progress_box is not None
        assert not w._color_progress_box.isHidden()
        assert w.colorScanProgress.maximum() == 60
        assert not w.btnToBlackAll.isEnabled()
        assert "Scanning colors" in w.btnToBlackAll.toolTip()
        assert _any_color(w) is None
        assert _page_has_color(w, 59) is None
        # The current page comes back first and can be flattened before the rest.
        end = time.monotonic() + 10
        while 0 not in w._toblack_inspect and time.monotonic() < end:
            qapp.processEvents()
            time.sleep(0.005)
        assert _page_has_color(w, 0) is True
        assert w.btnToBlackPage.isEnabled()
        # One colored page is enough to enable Flatten all pages.
        assert w.btnToBlackAll.isEnabled()
        assert "found so far" in w.btnToBlackAll.toolTip()
        w.btnColorScanCancel.click()
        qapp.processEvents()
        assert w._toblack_scan_state == "cancelled"
        assert w._color_progress_box.isHidden()
        assert w.btnColorScan.text() == "Scan colors"
    finally:
        w.close()
        qapp.processEvents()


def test_open_big_file_returns_quickly(qapp, tmp_path):
    src = _pdf(tmp_path / "big.pdf", 1500, colored=lambda i: True)
    w = _window(qapp)
    try:
        t0 = time.perf_counter()
        w.openFile(src, False)
        took = time.perf_counter() - t0
        rendered = sum(1 for im in w.viewer._images if im is not None)
        assert w.viewer.numPages() == 1500
        assert w.viewer._images[0] is not None
        assert rendered <= 2
        assert took < 3.0, "openFile took %.2fs" % took
        assert w._toblack_scan_state == "idle"
        assert getattr(w, "_toblack_scan", None) is None
    finally:
        w.close()
        qapp.processEvents()
    assert w._toblack_scan is None


def test_recovered_crops_do_not_render_every_page(qapp, tmp_path):
    src = _pdf(tmp_path / "cropped.pdf", 30, crop=(30, 40, 270, 360))
    w = _window(qapp)
    try:
        w.openFile(src, True)
        rendered = sum(1 for im in w.viewer._images if im is not None)
        assert rendered <= 2
        sels = [s for s in w.selections.items]
        assert len(sels) == 30
        # Same crop geometry as a rendered page would give: 30/300 of the width.
        w.viewer.currentPageIndex = 29
        img = w.viewer.getImage(29)
        s = [s for s in sels if s.pageIndex == 29][0]
        r = s.mapRectToImage(s.rect)
        assert abs(r.left() / img.width() - 0.1) < 0.01
        assert abs(r.top() / img.height() - 0.1) < 0.01
        wait_color_scan(w, qapp)
    finally:
        w.close()
        qapp.processEvents()
