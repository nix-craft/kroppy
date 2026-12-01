"""Trim buttons say ReTrim after the first trim, unless Re-detect is on."""
import pymupdf


def _sheet(path):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=500)
    # Inset black rectangle so AutoTrim has content to find.
    page.draw_rect(pymupdf.Rect(80, 90, 320, 410), color=(0, 0, 0), fill=(0, 0, 0))
    doc.save(path)
    doc.close()


def test_trim_buttons_say_retrim_after_first_trim(window, tmp_path, qapp):
    path = str(tmp_path / "sheet.pdf")
    _sheet(path)
    other = str(tmp_path / "other.pdf")
    _sheet(other)
    w = window
    w.resize(800, 600)
    w.show()
    qapp.processEvents()
    w.openFile(path, False)
    qapp.processEvents()
    assert w.ui.actionTrimMargins.text() == "Trim Margins"
    assert w.ui.actionTrimMarginsAll.text() == "Trim Margins"
    assert w.actionTrimMarginsEveryPage.text() == "Trim Margins on all pages"
    w.checkRecrop.setChecked(False)
    w.slotTrimMargins()
    qapp.processEvents()
    assert w._has_trimmed is True
    assert w.ui.actionTrimMargins.text() == "ReTrim Margins"
    assert w.ui.actionTrimMarginsAll.text() == "ReTrim Margins"
    assert w.actionTrimMarginsEveryPage.text() == "ReTrim Margins on all pages"
    w.checkRecrop.setChecked(True)
    qapp.processEvents()
    assert w.ui.actionTrimMargins.text() == "Trim Margins"
    assert w.actionTrimMarginsEveryPage.text() == "Trim Margins on all pages"
    w.checkRecrop.setChecked(False)
    qapp.processEvents()
    assert w.ui.actionTrimMargins.text() == "ReTrim Margins"
    w.openFile(other, False)
    qapp.processEvents()
    assert w._has_trimmed is False
    assert w.ui.actionTrimMargins.text() == "Trim Margins"
    assert w.actionTrimMarginsEveryPage.text() == "Trim Margins on all pages"
