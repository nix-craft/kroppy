"""Previews are built only for the page on screen; Save still encodes the rest."""
import hashlib
import time

from krop.scheduler import Scheduler


def test_scheduler_never_runs_previews_for_other_pages():
    s = Scheduler(workers=4, background=True)
    s.configure(5, 0)
    s.analyze_all = True
    s.add(("preview", 7, "jbig2", 0), {"kind": "preview", "xref": 7, "target": "jbig2", "page": 3})
    s.idle_at = 0
    assert s.pop() is None
    s.set_focus(3)
    job = s.pop()
    assert job is not None and job["page"] == 3


def test_drop_queued_previews_keeps_current_page():
    s = Scheduler(workers=4)
    s.configure(5, 2)
    s.add(("preview", 1, "jbig2", 0), {"kind": "preview", "page": 0})
    s.add(("preview", 2, "jbig2", 0), {"kind": "preview", "page": 2})
    s.add(("measure", 3, "jbig2"), {"kind": "measure", "page": 0})
    dropped = s.drop_queued_previews(keep_page=2)
    assert len(dropped) == 1
    assert ("preview", 2, "jbig2", 0) in s.jobs
    assert ("measure", 3, "jbig2") in s.jobs


def _streams(path):
    import pymupdf
    doc = pymupdf.open(path)
    out = []
    for page in doc:
        for im in page.get_images(full=True):
            out.append((im[8], hashlib.md5(doc.xref_stream_raw(im[0])).hexdigest()))
    doc.close()
    return out


def test_fast_flip_previews_only_shown_page_and_save_matches(window, tmp_path, qapp, monkeypatch):
    from krop import analyzepanel
    from tests.test_lazy_schedule import _gray_pdf, _wait

    started = []
    real = analyzepanel._run_queued

    def wrap(payload):
        if payload.get("kind") == "preview":
            started.append(int(payload.get("page") or 0))
        return real(payload)
    monkeypatch.setattr(analyzepanel, "_run_queued", wrap)

    def open_analyzed(path):
        w = window
        w.show()
        qapp.processEvents()
        w.openFile(path, False)
        w.actionAnalysis.setChecked(True)
        panel = w.analysisPanel
        panel.analyzeAllButton.click()
        assert _wait(qapp, lambda: len(getattr(panel, "_pages", {}) or {}) == 4
                     and all(p.get("scan") in ("cheap", "full") for p in panel._pages.values()), 30)
        assert _wait(qapp, lambda: getattr(panel, "_manual_done", False), 60)
        return w, panel

    src = _gray_pdf(tmp_path, 4)
    w, panel = open_analyzed(src)
    started.clear()
    # Flip quickly through pages 2 and 3, then stop on page 4.
    for idx in (1, 2, 3):
        w.viewer.currentPageIndex = idx
        qapp.processEvents()
        time.sleep(0.03)
        qapp.processEvents()
    _wait(qapp, lambda: False, 1.5)
    assert started, "the page on screen should get its preview"
    assert set(started) <= {3}, started
    queued = [j for j in panel._scheduler.jobs.values() if j.get("kind") == "preview"]
    assert all(j.get("page") == 3 for j in queued), queued
    assert all(int(p.get("page") or 0) == 3 for p in (getattr(panel, "_delayed_previews", {}) or {}).values())

    # Save with previews built only for page 4.
    import shutil
    from krop.pdfimage import apply_targets_to_file
    plan = panel.save_target_plan()
    assert any(str(it.get("target")) != "keep" for it in plan), plan
    out_a = str(tmp_path / "flip.pdf")
    shutil.copy(src, out_a)
    apply_targets_to_file(out_a, plan)

    # Fresh run where every page is shown long enough to be previewed.
    from krop import pdfimage
    pdfimage._CACHE.clear()
    w2, panel2 = open_analyzed(src)
    for idx in (0, 1, 2, 3):
        w2.viewer.currentPageIndex = idx
        qapp.processEvents()
        _wait(qapp, lambda: False, 1.0)
    plan2 = panel2.save_target_plan()
    out_b = str(tmp_path / "allshown.pdf")
    shutil.copy(src, out_b)
    apply_targets_to_file(out_b, plan2)
    a, b = _streams(out_a), _streams(out_b)
    assert a == b, (a, b)
