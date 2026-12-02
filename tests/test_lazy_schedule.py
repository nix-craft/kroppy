# -*- coding: utf-8 -*-
"""Lazy analysis: the first pass only, on every page, until something is asked for."""
from krop.scheduler import Scheduler, P1, P3


def _drain_cheap(s, count):
    got = []
    while True:
        spec = s.next_page_to_submit()
        if spec is None:
            return got
        got.append(spec)
        s.queued_pages.add(spec[0])
        s.mark_scanned(spec[0], "cheap")
        if len(got) > count + 2:
            raise AssertionError("scheduler did not stop")


def test_open_runs_only_the_first_pass_on_every_page_focus_first():
    s = Scheduler(idle_delay=999, workers=4, lazy=True)
    s.configure(4, 2)
    got = _drain_cheap(s, 4)
    assert [mode for _i, mode in got] == ["cheap"] * 4
    assert got[0][0] == 2  # the page on screen is first, but only a first pass
    assert sorted(i for i, _m in got) == [0, 1, 2, 3]
    assert s.next_page_to_submit() is None


def test_lazy_never_schedules_full_scan_or_measure_without_a_request():
    s = Scheduler(idle_delay=0, workers=4, lazy=True)
    s.configure(3, 0)
    _drain_cheap(s, 3)
    assert s.request_full(1) is False
    assert s.next_page_to_submit() is None
    assert s.tier({"kind": "measure", "page": 1, "xref": 5, "target": "jbig2"}) is None


def test_analyze_all_turns_on_full_scans():
    s = Scheduler(idle_delay=999, workers=4, lazy=True)
    s.configure(3, 0)
    _drain_cheap(s, 3)
    s.set_analyze_all(True)
    nxt = s.next_page_to_submit()
    assert nxt is not None and nxt[1] == "full"
    assert s.tier({"kind": "measure", "page": 2, "xref": 5, "target": "jbig2"}) == P3


def test_bulk_measure_job_runs_at_once_even_when_lazy():
    s = Scheduler(idle_delay=999, workers=4, lazy=True)
    s.configure(3, 0)
    job = {"kind": "measure", "page": 2, "xref": 5, "target": "jbig2", "bulk": True}
    assert s.tier(job) == P1


def test_configure_resets_analyze_all():
    s = Scheduler(lazy=True)
    s.set_analyze_all(True)
    s.configure(2, 0)
    assert s.analyze_all is False


def test_first_pass_candidates_list_every_target_blank_except_keep():
    from krop.analyze import first_pass_candidates
    from krop.imagetarget import ladder_ids
    rec = {"kind": "color", "bpc": 8, "filter_name": "DCT", "bytes": 1000}
    cands = first_pass_candidates(rec, 1000)
    ids = [c["id"] for c in cands]
    assert ids == [i for i in ladder_ids("color", 8, "DCT") if i != "keep"] + ["keep"]
    assert any(i.startswith("jpeg-") for i in ids) and any(i.startswith("indexed-") for i in ids)
    for c in cands:
        if c["id"] == "keep":
            assert c["est_bytes"] == 1000 and not c.get("unmeasured")
        else:
            assert c["unmeasured"] is True and c["pending"] is False
            assert c["est_bytes"] is None and c["error_mae"] is None


def test_unmeasured_label_is_a_dash_and_keep_has_numbers():
    from krop.analyzepanel import _candidate_label
    blank = {"id": "jbig2", "label": "bw-1 JBIG2", "unmeasured": True, "pending": False,
             "est_bytes": None, "error_mae": None}
    assert _candidate_label(blank).endswith("\u2014")
    assert "mae" not in _candidate_label(blank)
    done = dict(blank, unmeasured=False, est_bytes=2048, error_mae=0.4, over=False, savings_pct=90.0)
    assert "2.0 KB" in _candidate_label(done) and "mae 0.4" in _candidate_label(done)


def _gray_pdf(tmp_path, count=2):
    import numpy as np
    import pymupdf
    doc = pymupdf.open()
    for n in range(count):
        page = doc.new_page()
        arr = np.zeros((40, 80), np.uint8)
        arr[:, 20:40] = 85 + n
        arr[:, 40:60] = 170
        arr[:, 60:] = 255
        pix = pymupdf.Pixmap(pymupdf.csGRAY, 80, 40, arr.tobytes(), False)
        page.insert_image(pymupdf.Rect(72, 72, 300, 200), pixmap=pix)
    path = str(tmp_path / "lazy.pdf")
    doc.save(path)
    doc.close()
    return path


def _wait(qapp, cond, secs=15):
    import time
    end = time.time() + secs
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.03)
    return False


def test_open_lists_all_targets_blank_then_pick_measures_only_that_one(window, tmp_path, qapp):
    w = window
    w.show()
    qapp.processEvents()
    w.actionAnalysis.setChecked(True)
    w.openFile(_gray_pdf(tmp_path), False)
    panel = w.analysisPanel
    assert _wait(qapp, lambda: len(getattr(panel, "_pages", {}) or {}) == 2
                 and all(p.get("scan") == "cheap" for p in panel._pages.values()))
    # Nothing beyond the first pass runs, on any page, including the one on screen.
    _wait(qapp, lambda: False, 1.5)
    assert all(p.get("scan") == "cheap" for p in panel._pages.values())
    child = panel.tree.topLevelItem(0).child(0)
    combo = panel.target_combo(child)
    ids = [combo.itemData(i) for i in range(combo.count())]
    assert "keep" in ids and len(ids) > 5
    for i, tid in enumerate(ids):
        text = combo.itemText(i)
        if tid == "keep":
            assert text.startswith("keep")
        else:
            assert text.rstrip().endswith("\u2014"), text
    # Pick one target: only that entry gets numbers.
    pick = "gray-4" if "gray-4" in ids else [t for t in ids if t != "keep"][0]
    combo.setCurrentIndex(combo.findData(pick))
    im = panel._data["pages"][0]["images"][0] if panel._data and panel._data.get("pages") else \
        panel._pages[1]["images"][0]
    assert _wait(qapp, lambda: next(c for c in im["candidates"] if c["id"] == pick).get("est_bytes") is not None)
    others = [c for c in im["candidates"] if c["id"] not in (pick, "keep")]
    assert others and all(c.get("unmeasured") for c in others)
    assert all(c.get("est_bytes") is None for c in others)
    # The other page was not touched.
    other = panel._pages[2]["images"][0]
    assert all(c.get("unmeasured") for c in other["candidates"] if c["id"] != "keep")


def test_target_for_all_images_measures_only_that_target_per_image(window, tmp_path, qapp):
    w = window
    w.show()
    qapp.processEvents()
    w.actionAnalysis.setChecked(True)
    w.openFile(_gray_pdf(tmp_path, 3), False)
    panel = w.analysisPanel
    assert _wait(qapp, lambda: len(getattr(panel, "_pages", {}) or {}) == 3
                 and all(p.get("scan") == "cheap" for p in panel._pages.values()))
    panel.apply_document_target("gray-4")
    assert panel.bulkProgress.maximum() >= 3

    def done():
        return all(next(c for c in p["images"][0]["candidates"] if c["id"] == "gray-4").get("est_bytes")
                   is not None for p in panel._pages.values())
    assert _wait(qapp, done, 20)
    for p in panel._pages.values():
        others = [c for c in p["images"][0]["candidates"] if c["id"] not in ("gray-4", "keep")]
        assert all(c.get("unmeasured") for c in others)
        assert p.get("scan") == "cheap"
