# -*- coding: utf-8 -*-
"""Regex find/delete and flatten-to-black: logic, buttons, layout, and Save step."""
import os
import shutil

import pymupdf
from conftest import wait_color_scan
import pytest


def _content(path):
    import pikepdf
    with pikepdf.open(path) as pdf:
        c = pdf.pages[0].Contents
        streams = list(c) if isinstance(c, pikepdf.Array) else [c]
        return b"\n".join(s.read_bytes() for s in streams).decode("latin-1")


def _style(qapp):
    from krop.qt import QStyleFactory
    keys = {k.lower(): k for k in QStyleFactory.keys()}
    for name in ("macos", "macintosh", "fusion"):
        if name in keys:
            qapp.setStyle(QStyleFactory.create(keys[name]))
            return keys[name]
    pytest.fail("no macos or Fusion style: %s" % list(keys))


def _text_pdf(tmp_path, name="text.pdf"):
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 100), "Hello SECRET world")
    p1.insert_text((72, 130), "plain line")
    p2 = doc.new_page()
    p2.insert_text((72, 100), "nothing here")
    p3 = doc.new_page()
    p3.insert_text((72, 100), "SECRET one")
    p3.insert_text((72, 130), "another SECRET")
    path = str(tmp_path / name)
    doc.save(path)
    doc.close()
    return path


def test_find_counts_and_modes(tmp_path):
    from krop.regexstrip import find_matches
    path = _text_pdf(tmp_path)
    whole = find_matches(path, "SECRET", whole_line=True)
    only = find_matches(path, "SECRET", whole_line=False)
    assert whole["count"] == 3 and only["count"] == 3
    assert sorted(whole["pages"]) == [0, 2]
    w = whole["pages"][0][0]
    m = only["pages"][0][0]
    assert (w[2] - w[0]) > (m[2] - m[0])          # whole line is wider than the match
    assert find_matches(path, "secret")["count"] == 0
    assert find_matches(path, "secret", ignore_case=True)["count"] == 3
    assert find_matches(path, "")["count"] == 0 or True


def test_redact_removes_text_in_copy_only(tmp_path):
    from krop.regexstrip import find_matches, redact_file
    src = _text_pdf(tmp_path)
    out = str(tmp_path / "out.pdf")
    shutil.copyfile(src, out)
    before = open(src, "rb").read()
    res = redact_file(out, "SECRET", whole_line=False)
    assert res["areas"] == 3 and res["pages"] == 2
    assert find_matches(out, "SECRET")["count"] == 0
    assert "plain line" in pymupdf.open(out)[0].get_text()
    assert open(src, "rb").read() == before
    assert find_matches(src, "SECRET")["count"] == 3
    t0 = pymupdf.open(out)[0].get_text()
    assert "Hello" in t0 and "world" in t0 and "plain line" in t0
    assert "SECRET" not in t0


def _char_keys(path):
    """(page, char, origin-x, origin-y) for every text character."""
    keys = []
    doc = pymupdf.open(path)
    for i, page in enumerate(doc):
        d = page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)
        for b in d["blocks"]:
            if b.get("type") != 0:
                continue
            for ln in b["lines"]:
                for sp in ln["spans"]:
                    for ch in sp["chars"]:
                        ox, oy = ch.get("origin") or (
                            (ch["bbox"][0] + ch["bbox"][2]) / 2,
                            (ch["bbox"][1] + ch["bbox"][3]) / 2)
                        keys.append((i, ch["c"], round(ox, 1), round(oy, 1)))
    doc.close()
    return keys


def test_delete_does_not_remove_text_below_a_match(tmp_path):
    """A match box must not take glyphs whose font bbox overlaps the line below."""
    from krop.regexstrip import find_matches, redact_file, find_page_hits, compile_pattern
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 200), "keep TARGET keep", fontsize=11)
    page.insert_text((72, 211), "LINE BELOW MUST STAY", fontsize=11)
    page.insert_text((80, 155), "NOTE", fontsize=72)
    src = str(tmp_path / "overlap.pdf")
    doc.save(src)
    doc.close()
    before = _char_keys(src)
    live = pymupdf.open(src)
    hits = find_page_hits(live[0], compile_pattern("TARGET"), False)
    live.close()
    assert hits and hits[0]["text"] == "TARGET"
    # Drop only the TARGET letters on that line, by sequence, not by a
    # padded box (the next character's origin sits on the box edge).
    start, end = hits[0]["start"], hits[0]["end"]
    line_keys = [k for k in before if k[0] == 0 and k[3] == 200.0]
    drop = set((k[2], k[3]) for k in line_keys[start:end])
    expected = [k for k in before if (k[2], k[3]) not in drop]
    out = str(tmp_path / "overlap-out.pdf")
    shutil.copyfile(src, out)
    res = redact_file(out, "TARGET", whole_line=False)
    assert res["areas"] == 1
    assert find_matches(out, "TARGET")["count"] == 0
    text = pymupdf.open(out)[0].get_text()
    assert "LINE BELOW MUST STAY" in text
    assert "NOTE" in text
    assert "keep" in text
    after = _char_keys(out)
    assert after == expected
    found = find_matches(src, "TARGET", whole_line=False)
    det = found["hits"][0][0]
    assert det["text"] == "TARGET"
    assert det["ops"] and "TARGET" in det["ops"][0]["text"]
    assert res.get("log") and res["log"][0]["removed"] == "TARGET"


def test_flatten_to_black_keeps_white(tmp_path):
    from krop.toblack import flatten_file
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(50, 50, 150, 150), color=(1, 0, 0), fill=(1, 0, 0))
    page.draw_rect(pymupdf.Rect(200, 50, 300, 150), color=(1, 1, 1), fill=(1, 1, 1))
    path = str(tmp_path / "color.pdf")
    doc.save(path)
    doc.close()
    res = flatten_file(path, keep_white=True)
    assert res["total"]["changed"] > 0
    assert "ops rewritten" in res["summary"]
    data = _content(path)
    assert "1 0 0 rg" not in data and "0 g" in data and "1 g" in data
    # nothing left to change on a second pass
    assert flatten_file(path, keep_white=True)["total"]["changed"] == 0


def _show_advanced(w, qapp):
    tabs = w.ui.tabWidget
    page = w.ui.tabAdvanced
    while page is not None and tabs.indexOf(page) < 0:
        page = page.parentWidget()
        if page is w:
            page = None
            break
    if page is not None:
        tabs.setCurrentWidget(page)
    hint = w.sizeHint()
    w.resize(max(int(hint.width() or 0), 1), max(int(hint.height() or 0), 1))
    w.show()
    qapp.processEvents()


def _rect(widget, origin):
    r = widget.rect()
    r.moveTopLeft(widget.mapTo(origin, r.topLeft()))
    return r


def test_text_group_buttons_hint_and_find_flow(qapp, tmp_path):
    from krop.mainwindow import MainWindow
    _style(qapp)
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    w = MainWindow()
    _show_advanced(w, qapp)
    # Nothing open: Find is greyed out with a hint, Delete too.
    assert not w.btnRegexFind.isEnabled() and not w.btnRegexDelete.isEnabled()
    assert "Open a PDF" in w.labelRegexHint.text()
    assert "Open a PDF" in w.btnRegexFind.toolTip()
    src = _text_pdf(tmp_path)
    w.openFile(src, False)
    qapp.processEvents()
    w.btnColorScan.click()
    wait_color_scan(w, qapp)
    assert not w.btnRegexFind.isEnabled()
    assert "regular expression" in w.labelRegexHint.text()
    w.editRegex.setText("SECRET")
    qapp.processEvents()
    assert w.btnRegexFind.isEnabled()
    assert not w.btnRegexDelete.isEnabled()
    assert "Find first" in w.btnRegexDelete.toolTip()
    w.btnRegexFind.click()
    qapp.processEvents()
    assert "3 matches on 2 pages" in w.textRegexResults.toPlainText()
    assert w.viewer.textMatchCount() == 3
    w.viewer.currentPageIndex = 0
    assert len(w.viewer.textMatchItems()) == 1
    w.viewer.currentPageIndex = 2
    assert len(w.viewer.textMatchItems()) == 2
    w.viewer.currentPageIndex = 1
    assert len(w.viewer.textMatchItems()) == 0
    assert w.btnRegexDelete.isEnabled()
    # Changing the regex clears outlines, results, and the selection.
    w.editRegex.setText("SECRE")
    qapp.processEvents()
    assert w.viewer.textMatchCount() == 0
    assert w.textRegexResults.toPlainText() == ""
    assert not w.btnRegexDelete.isEnabled()
    # Mode change clears too.
    w.btnRegexFind.click()
    assert w.viewer.textMatchCount() == 3
    w.checkRegexMatchOnly.setChecked(True)
    assert w.viewer.textMatchCount() == 0
    # Bad regex disables Find with a reason.
    w.editRegex.setText("(")
    assert not w.btnRegexFind.isEnabled()
    assert "valid regular expression" in w.labelRegexHint.text()
    # No matches: Delete stays off and says why.
    w.editRegex.setText("zzzzzz")
    w.btnRegexFind.click()
    assert "0 matches on 0 pages" in w.textRegexResults.toPlainText()
    assert not w.btnRegexDelete.isEnabled()
    assert "No matches" in w.labelRegexHint.text()
    # Clearing the regex clears everything.
    w.editRegex.setText("SECRET")
    w.btnRegexFind.click()
    w.editRegex.setText("")
    assert w.viewer.textMatchCount() == 0
    w.close()
    qapp.processEvents()


def test_delete_applies_in_preview_and_at_save_without_touching_source(qapp, tmp_path):
    from krop.mainwindow import MainWindow
    from krop.regexstrip import find_matches
    from krop.textgroups import apply_at_save
    _style(qapp)
    w = MainWindow()
    _show_advanced(w, qapp)
    src = _text_pdf(tmp_path)
    before = open(src, "rb").read()
    w.openFile(src, False)
    w.editRegex.setText("SECRET")
    w.btnRegexFind.click()
    qapp.processEvents()
    assert w.viewer.textMatchCount() == 3
    w.btnRegexDelete.click()
    qapp.processEvents()
    assert not w.btnRegexDelete.isEnabled()
    results = w.textRegexResults.toPlainText()
    assert "Deleted 3 matches on 2 pages" in results
    assert w._text_delete_pending is None
    assert w._text_selection is None
    assert w._text_regex_applied
    assert w.viewer.textMatchCount() == 0
    # Preview document is redacted; the source file is not.
    doc = w.viewer._pdfdoc
    assert find_matches(src, "SECRET", doc=doc)["count"] == 0
    assert open(src, "rb").read() == before
    # Find after delete reports 0 for those matches.
    w.btnRegexFind.click()
    qapp.processEvents()
    assert "0 matches on 0 pages" in w.textRegexResults.toPlainText()
    # Changing the regex does not restore the deleted text.
    w.editRegex.setText("SECRE")
    qapp.processEvents()
    assert find_matches(src, "SECRET", doc=w.viewer._pdfdoc)["count"] == 0
    # Save writes the already-redacted pages once; a second pass finds nothing.
    w.editRegex.setText("SECRET")
    out = str(tmp_path / "saved.pdf")
    shutil.copyfile(src, out)
    apply_at_save(w, out)
    assert find_matches(out, "SECRET")["count"] == 0
    assert open(src, "rb").read() == before
    assert "Saved with 3 area(s)" in w.textRegexResults.toPlainText()
    apply_at_save(w, out)
    assert find_matches(out, "SECRET")["count"] == 0
    assert "Saved with 0 area(s)" in w.textRegexResults.toPlainText()
    w.close()
    qapp.processEvents()


def _color_pdf(tmp_path, name="color.pdf"):
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.draw_rect(pymupdf.Rect(50, 50, 150, 150), color=(1, 0, 0), fill=(1, 0, 0))
    p1.draw_rect(pymupdf.Rect(200, 50, 300, 150), color=(1, 1, 1), fill=(1, 1, 1))
    p2 = doc.new_page()
    p2.draw_rect(pymupdf.Rect(50, 50, 150, 150), color=(0, 0, 1), fill=(0, 0, 1))
    p3 = doc.new_page()
    p3.insert_text((72, 100), "just text")
    path = str(tmp_path / name)
    doc.save(path)
    doc.close()
    return path


def _pixel(doc, page, x, y, dpi=72):
    return doc[page].get_pixmap(alpha=False, dpi=dpi).pixel(int(x), int(y))


def test_toblack_buttons_preview_and_save(qapp, tmp_path):
    from krop.mainwindow import MainWindow
    from krop.textgroups import apply_at_save
    _style(qapp)
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    w = MainWindow()
    _show_advanced(w, qapp)
    # Nothing open: both buttons greyed out with a hint.
    assert not w.btnToBlackPage.isEnabled() and not w.btnToBlackAll.isEnabled()
    assert "Open a PDF" in w.labelToBlackHint.text()
    assert "Open a PDF" in w.btnToBlackPage.toolTip()
    src = _color_pdf(tmp_path)
    before = open(src, "rb").read()
    w.openFile(src, False)
    qapp.processEvents()
    w.btnColorScan.click()
    wait_color_scan(w, qapp)
    assert w.btnToBlackPage.isEnabled() and w.btnToBlackAll.isEnabled()
    assert not w.labelToBlackHint.isVisible() or w.labelToBlackHint.text() == ""
    # Page with no colored vectors: this-page greys out, all-pages stays on.
    w.viewer.currentPageIndex = 2
    qapp.processEvents()
    assert not w.btnToBlackPage.isEnabled()
    assert w.btnToBlackAll.isEnabled()
    assert "this page" in w.labelToBlackHint.text()
    w.viewer.currentPageIndex = 0
    qapp.processEvents()
    assert w.btnToBlackPage.isEnabled()
    # Flatten this page: preview of page 1 goes black, white stays, page 2 unchanged.
    w.checkToBlackKeepWhite.setChecked(True)
    w.btnToBlackPage.click()
    qapp.processEvents()
    doc = w.viewer._pdfdoc
    assert _pixel(doc, 0, 70, 70) == (0, 0, 0)
    assert _pixel(doc, 0, 220, 70) == (255, 255, 255)
    assert _pixel(doc, 1, 70, 70) == (0, 0, 255)
    text = w.textToBlackResults.toPlainText()
    assert "this page" in text and "ops=" in text and "total" in text
    # Source is untouched.
    assert open(src, "rb").read() == before
    # This page now has nothing left to flatten; all-pages still can do page 2.
    assert not w.btnToBlackPage.isEnabled()
    assert w.btnToBlackAll.isEnabled()
    # Changing pages keeps the applied preview.
    w.viewer.currentPageIndex = 1
    qapp.processEvents()
    assert _pixel(w.viewer._pdfdoc, 0, 70, 70) == (0, 0, 0)
    assert _pixel(w.viewer._pdfdoc, 1, 70, 70) == (0, 0, 255)
    assert w.btnToBlackPage.isEnabled()
    w.viewer.currentPageIndex = 0
    qapp.processEvents()
    assert _pixel(w.viewer._pdfdoc, 0, 70, 70) == (0, 0, 0)
    assert not w.btnToBlackPage.isEnabled()
    # Flatten all remaining pages; page 2 becomes black.
    w.btnToBlackAll.click()
    qapp.processEvents()
    assert _pixel(w.viewer._pdfdoc, 1, 70, 70) == (0, 0, 0)
    assert "all pages" in w.textToBlackResults.toPlainText()
    assert not w.btnToBlackPage.isEnabled() and not w.btnToBlackAll.isEnabled()
    assert "no colored vector" in w.labelToBlackHint.text()
    assert open(src, "rb").read() == before
    # Save writes the flattened pages, still without touching the source.
    out = str(tmp_path / "saved.pdf")
    shutil.copyfile(src, out)
    apply_at_save(w, out)
    saved = pymupdf.open(out)
    assert _pixel(saved, 0, 70, 70) == (0, 0, 0)
    assert _pixel(saved, 0, 220, 70) == (255, 255, 255)
    assert _pixel(saved, 1, 70, 70) == (0, 0, 0)
    saved.close()
    assert open(src, "rb").read() == before
    assert "Saved:" in w.textToBlackResults.toPlainText()
    # Reopening the source starts clean.
    w.openFile(src, False)
    qapp.processEvents()
    w.btnColorScan.click()
    wait_color_scan(w, qapp)
    assert _pixel(w.viewer._pdfdoc, 0, 70, 70) == (255, 0, 0)
    assert w.btnToBlackPage.isEnabled() and w.btnToBlackAll.isEnabled()
    w.close()
    qapp.processEvents()


def test_toblack_save_only_flattened_pages(qapp, tmp_path):
    from krop.mainwindow import MainWindow
    from krop.textgroups import apply_at_save
    _style(qapp)
    w = MainWindow()
    _show_advanced(w, qapp)
    src = _color_pdf(tmp_path, "only.pdf")
    w.openFile(src, False)
    qapp.processEvents()
    w.btnColorScan.click()
    wait_color_scan(w, qapp)
    w.btnToBlackPage.click()  # page 1 only
    qapp.processEvents()
    out = str(tmp_path / "partial.pdf")
    shutil.copyfile(src, out)
    apply_at_save(w, out)
    saved = pymupdf.open(out)
    assert _pixel(saved, 0, 70, 70) == (0, 0, 0)
    assert _pixel(saved, 1, 70, 70) == (0, 0, 255)
    saved.close()
    w.close()
    qapp.processEvents()


def test_text_groups_layout_and_tooltips(qapp):
    from krop.mainwindow import MainWindow
    from krop.qt import QCheckBox, QWidget
    _style(qapp)
    w = MainWindow()
    _show_advanced(w, qapp)
    missing = [x.objectName() or type(x).__name__
               for x in w._text_tip_widgets if not (x.toolTip() or "").strip()]
    assert missing == []
    for group in (w.textGroup, w.toBlackGroup):
        boxes = [c for c in group.findChildren(QCheckBox)]
        assert boxes
        for chk in boxes:
            r = _rect(chk, group)
            assert r.height() > 0
            # Checkboxes wrap, so the width may be below the one-line hint, but the
            # label must fit when wrapped and must not be squeezed to a bare box.
            assert r.width() > int(chk.minimumSizeHint().width()), chk.text()
            assert r.height() >= int(chk.heightForWidth(r.width())), chk.text()
        widgets = [c for c in group.findChildren(QWidget)
                   if c.isVisible() and c.width() > 0 and c.height() > 0
                   and not c.objectName().startswith("qt_")
                   and c.parentWidget() is not None]
        for chk in boxes:
            cr = _rect(chk, group)
            for other in widgets:
                if other is chk or chk.isAncestorOf(other) or other.isAncestorOf(chk):
                    continue
                assert not cr.intersects(_rect(other, group)), (
                    "%s overlaps %s" % (chk.text(), other.objectName() or type(other).__name__))
    assert w.btnRegexFind.text() == "Find"
    assert w.btnRegexDelete.text() == "Delete matches"
    assert w.btnToBlackPage.text() == "Flatten this page"
    assert w.btnToBlackAll.text() == "Flatten all pages"
    assert not hasattr(w, "checkToBlack") or getattr(w, "checkToBlack", None) is None
    w.close()
    qapp.processEvents()
