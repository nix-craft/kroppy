# -*- coding: utf-8 -*-
"""Analysis caches stay bounded and evicted encodings come back identical."""
import numpy as np


def _page(shift=0):
    arr = np.full((240, 200, 3), 245 - shift, dtype=np.uint8)
    arr[20:30, 10:190] = 15
    arr[60:200, 40:60] = (200, 30, 30)
    return arr


def test_planes_are_stored_compressed_and_restored(tmp_path):
    from krop.desky import encode_bilevel
    from krop import pdfimage

    path = str(tmp_path / "a.pdf")
    full = encode_bilevel(_page(), prefer_jbig2=True)
    assert full and full.get("data")
    pdfimage.remember(path, 3, "jbig2", full, {"id": "jbig2"})
    item = pdfimage._CACHE[pdfimage._cache_key(path, 3, "jbig2")]
    stored = item["encoded"]
    assert stored.get("plane") is None and stored.get("plane_z") is not None
    got = pdfimage.cached_encoded(path, 3, "jbig2")
    assert np.array_equal(got["plane"], full["plane"] if full.get("plane") is not None
                          else full["recon"][..., 0])
    # The cache itself stays compressed after a read.
    assert stored.get("plane") is None


def test_cache_budget_drops_payload_but_keeps_entry_and_reencodes(tmp_path, monkeypatch):
    import pymupdf
    from krop import pdfimage
    from krop.imagetarget import encode_file_image

    src = str(tmp_path / "src.pdf")
    doc = pymupdf.open()
    for i in range(3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, 200, 240, _page(10 * i).tobytes(), False)
        page = doc.new_page(width=200, height=240)
        page.insert_image(page.rect, pixmap=pix)
    doc.save(src)
    doc.close()
    xrefs = [p.get_images()[0][0] for p in pymupdf.open(src)]

    first = encode_file_image(src, xrefs[0], "gray-4", 0, "")
    before = pdfimage.cached_encoded(src, xrefs[0], "gray-4")
    assert before and before.get("data")
    monkeypatch.setattr(pdfimage, "CACHE_BUDGET", 1)
    for x in xrefs[1:]:
        encode_file_image(src, x, "gray-4", 0, "")
    # Oldest payload was dropped, its measurement entry stays.
    assert not pdfimage.payload_cached(src, xrefs[0], "gray-4")
    assert pdfimage.cached_entry(src, xrefs[0], "gray-4") == first
    # Asking again encodes it again, with the same bytes.
    again = encode_file_image(src, xrefs[0], "gray-4", 0, "")
    after = pdfimage.cached_encoded(src, xrefs[0], "gray-4")
    assert again == first
    assert after["data"] == before["data"]
    assert np.array_equal(after["plane"], before["plane"])
    assert after.get("flate_raw") == before.get("flate_raw")


def test_source_pixel_cache_is_bounded(tmp_path, monkeypatch):
    import pymupdf
    from krop import imagetarget

    src = str(tmp_path / "src.pdf")
    doc = pymupdf.open()
    for i in range(4):
        pix = pymupdf.Pixmap(pymupdf.csRGB, 200, 240, _page(10 * i).tobytes(), False)
        page = doc.new_page(width=200, height=240)
        page.insert_image(page.rect, pixmap=pix)
    doc.save(src)
    doc.close()
    imagetarget.clear_source_caches()
    monkeypatch.setattr(imagetarget, "PIXELS_BUDGET", 1)
    for p in pymupdf.open(src):
        imagetarget._load_xref_array(src, p.get_images()[0][0])
    assert len(imagetarget._PIXELS) == 1
    imagetarget.clear_source_caches()
    assert not imagetarget._PIXELS and not imagetarget._STREAMS
