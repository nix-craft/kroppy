"""Trim All in individual mode must not copy one page's analysis onto the others."""


def _full_page(number, label, target, xref, chosen):
    return {
        "page": number, "label": label, "target": target, "scan": "full",
        "images": [{
            "xref": xref, "page": number, "pages": [number], "shared": False,
            "chosen_target": chosen, "recommended_target": chosen, "target": chosen,
            "detail": "xref %s unique-p%s" % (xref, number),
            "target_text": chosen,
            "candidates": [
                {"id": chosen, "label": chosen, "over": False, "pending": False, "est_bytes": 100 * number},
                {"id": "keep", "label": "keep", "over": False},
            ],
        }],
        "image_count": 1, "blocker_count": 0,
        "image_bytes": 1000 * number, "image_est": 100 * number, "savings_pct": 90.0,
    }


def _snapshot(panel, count):
    rows = []
    for number in range(1, count + 1):
        rec = panel._pages[number]
        im = (rec.get("images") or [{}])[0]
        rows.append((rec.get("label"), rec.get("target"), rec.get("scan"),
                     im.get("xref"), im.get("chosen_target")))
    return rows


def test_trim_all_individual_keeps_per_page_analysis(window, scan, qapp):
    """After a finished analysis, Trim Margins on all pages must not copy page 1 onto the rest."""
    w = window
    w.show()
    w.openFile(scan)
    qapp.processEvents()
    panel = w.analysisPanel
    panel.show()
    qapp.processEvents()
    count = w.viewer.numPages()
    assert count >= 3

    # Drop any in-flight first-pass jobs so they cannot land mid-test.
    panel._ladder_gen = getattr(panel, "_ladder_gen", 0) + 1
    if getattr(panel, "_scheduler", None) is not None:
        panel._scheduler.jobs.clear()
        panel._scheduler.queued_pages.clear()
        panel._scheduler.set_background(False)
        for index in range(count):
            panel._scheduler.mark_scanned(index, "full")

    specs = [
        (1, "COLOR", "color", 20, "jpeg-45"),
        (2, "BW", "bw-1", 39, "1bpp"),
        (3, "GRAY", "gray-8", 58, "gray-4"),
        (4, "BW", "bw-1", 77, "jbig2"),
    ]
    panel.begin(count)
    panel._ladder_gen = getattr(panel, "_ladder_gen", 0) + 1
    if getattr(panel, "_scheduler", None) is not None:
        panel._scheduler.jobs.clear()
        panel._scheduler.queued_pages.clear()
        panel._scheduler.set_background(False)
        for index in range(count):
            panel._scheduler.mark_scanned(index, "full")
    for spec in specs[:count]:
        panel.add_page(_full_page(*spec))
    qapp.processEvents()
    before = _snapshot(panel, count)
    assert len(set(before)) == count
    assert before[0][0] == "COLOR"
    assert before[1][0] == "BW"

    # A late cheap first-pass result must not wipe a finished full page.
    cheap = {
        "page": 2, "label": "COLOR", "target": "color", "scan": "cheap",
        "images": [{
            "xref": 39, "page": 2, "pages": [2], "chosen_target": "keep",
            "recommended_target": "keep", "target": "keep",
            "candidates": [{"id": "keep", "label": "keep", "over": False}],
        }],
        "image_count": 1, "blocker_count": 0,
    }
    panel.add_page(cheap)
    qapp.processEvents()
    assert _snapshot(panel, count) == before
    panel._on_work({
        "payload": {"kind": "page", "page": 1, "cheap": True, "gen": panel._ladder_gen},
        "result": dict(cheap, page=1, images=[{
            "xref": 20, "page": 1, "pages": [1], "chosen_target": "keep",
            "recommended_target": "keep", "target": "keep",
            "candidates": [{"id": "keep", "label": "keep", "over": False}],
        }]),
        "error": None,
    })
    qapp.processEvents()
    assert _snapshot(panel, count) == before

    w.ui.radioSelIndividual.setChecked(True)
    qapp.processEvents()
    w.actionTrimMarginsEveryPage.trigger()
    qapp.processEvents()

    after = _snapshot(panel, count)
    assert after == before
    for spec in specs[:count]:
        row = panel._row_for_page(spec[0])
        assert row is not None
        assert row.text(1) == spec[1]
        assert row.text(2) == spec[2]
    # Page rows are still different from page 1, not a copy of it.
    assert panel._row_for_page(2).text(1) != panel._row_for_page(1).text(1)
    assert panel._row_for_page(3).text(2) != panel._row_for_page(1).text(2)
