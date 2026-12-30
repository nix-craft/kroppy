"""Fast image placement lookups give the same rectangles as get_image_rects."""
import time
import pymupdf
import pytest
from PIL import Image

from krop.imagerects import find_placement, image_rects, page_image_map


def _png(path, size, color):
    Image.new("RGB", size, color).save(str(path))
    return str(path)


@pytest.fixture
def cases(tmp_path):
    a = _png(tmp_path / "a.png", (400, 300), (200, 30, 30))
    b = _png(tmp_path / "b.png", (200, 200), (30, 30, 200))
    doc = pymupdf.open()
    p = doc.new_page(width=612, height=792)  # same image twice
    p.insert_image(pymupdf.Rect(50, 50, 250, 200), filename=a)
    p.insert_image(pymupdf.Rect(300, 400, 500, 550), filename=a)
    p = doc.new_page(width=612, height=792)  # image inside a Form XObject
    src = pymupdf.open()
    sp = src.new_page(width=200, height=150)
    sp.insert_image(sp.rect, filename=b)
    p.show_pdf_page(pymupdf.Rect(100, 100, 500, 400), src, 0)
    p = doc.new_page(width=612, height=792)  # rotated
    p.insert_image(pymupdf.Rect(50, 50, 250, 200), filename=a)
    p.set_rotation(90)
    p = doc.new_page(width=612, height=792)  # cropped and rotated
    p.insert_image(pymupdf.Rect(100, 100, 300, 250), filename=a)
    p.set_cropbox(pymupdf.Rect(50, 40, 560, 700))
    p.set_rotation(270)
    p = doc.new_page(width=612, height=792)
    p.insert_image(pymupdf.Rect(100, 100, 300, 250), filename=b)
    p.set_cropbox(pymupdf.Rect(20, 30, 600, 760))
    p.set_rotation(180)
    p = doc.new_page(width=612, height=792)  # form placed twice, page rotated
    p.show_pdf_page(pymupdf.Rect(100, 100, 300, 250), src, 0)
    p.show_pdf_page(pymupdf.Rect(320, 400, 520, 550), src, 0, rotate=90)
    p.set_rotation(90)
    path = str(tmp_path / "cases.pdf")
    doc.save(path)
    doc.close()
    return path


def test_fast_rects_equal_get_image_rects(cases):
    doc = pymupdf.open(cases)
    seen_multi = seen_fallback = False
    for page in doc:
        xrefs = sorted({im[0] for im in page.get_images(full=True)})
        for xref in xrefs:
            old = [tuple(r) for r in page.get_image_rects(xref)]
            new = [tuple(r) for r in image_rects(page, xref)]
            assert new == old, (page.number, xref, old, new)
            seen_multi = seen_multi or len(old) > 1
        seen_fallback = seen_fallback or bool(page_image_map(page).get("_fallback"))
        assert image_rects(page, 999999) == []
    assert seen_multi, "fixture should place one image more than once"
    assert seen_fallback, "a form placed twice should fall back to get_image_rects"
    doc.close()


def test_find_placement_matches_scan(cases):
    doc = pymupdf.open(cases)
    xrefs = sorted({im[0] for p in doc for im in p.get_images(full=True)})
    for xref in xrefs:
        old_i, old_r = 0, None
        for i, page in enumerate(doc):
            rects = page.get_image_rects(xref)
            if rects:
                old_i, old_r = i, rects[0]
                break
        i, r = find_placement(doc, xref)
        assert i == old_i
        assert (None if r is None else tuple(r)) == (None if old_r is None else tuple(old_r))
    doc.close()


def test_viewer_placement_rects_use_fast_lookup(cases, monkeypatch):
    from krop import vieweritem
    doc = pymupdf.open(cases)
    page = doc[2]
    xref = page.get_images()[0][0]

    def boom(*a, **k):
        raise AssertionError("slow get_image_rects used")
    monkeypatch.setattr(pymupdf.Page, "get_image_rects", boom)
    assert image_rects(page, xref)
    doc.close()
