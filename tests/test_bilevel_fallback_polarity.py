# -*- coding: utf-8 -*-
"""The 1-bit Flate fallback (no JBIG2, no single-strip CCITT) must keep polarity.

Seen on desky: Save re-encodes cached 1-bit images that hard crop skipped.
When the jbig2 tool fails and libtiff writes CCITT in several strips, the
Flate fallback packed black pixels as 1, which PDF DeviceGray shows as white,
so those pages came out inverted.
"""
import io
import zlib

import numpy as np
import pikepdf
import pymupdf
from PIL import Image


def _pattern(w=96, h=72, shift=0):
    img = np.full((h, w), 255, dtype=np.uint8)
    img[8 + shift:12 + shift, 6:80] = 0
    img[30:50, 20 + shift:26 + shift] = 0
    img[60:64, 10:90] = 0
    return img


def _ccitt(img):
    buf = io.BytesIO()
    Image.fromarray(img).convert("1").save(buf, format="TIFF", compression="group4")
    data = buf.getvalue()
    with Image.open(io.BytesIO(data)) as t:
        off, cnt = t.tag_v2[273], t.tag_v2[279]
    off = off[0] if isinstance(off, tuple) else off
    cnt = cnt[0] if isinstance(cnt, tuple) else cnt
    return data[int(off):int(off) + int(cnt)]


def _write_ccitt_pdf(path, pages):
    """pages: list of (image, decode, blackis1). One CCITT G4 image per page,
    wrapped in Flate like the copier's scans."""
    pdf = pikepdf.new()
    for img, decode, blackis1 in pages:
        h, w = img.shape
        st = pikepdf.Stream(pdf, zlib.compress(_ccitt(img)))
        st.Type = pikepdf.Name.XObject
        st.Subtype = pikepdf.Name.Image
        st.Width, st.Height = w, h
        st.BitsPerComponent = 1
        st.ColorSpace = pikepdf.Name.DeviceGray
        st.Filter = pikepdf.Array([pikepdf.Name.FlateDecode, pikepdf.Name.CCITTFaxDecode])
        parms = pikepdf.Dictionary(K=-1, Columns=w, Rows=h)
        if blackis1:
            parms.BlackIs1 = True
        st.DecodeParms = pikepdf.Array([None, parms])
        if decode is not None:
            st.Decode = pikepdf.Array(decode)
        page = pdf.add_blank_page(page_size=(w, h))
        page.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=st))
        page.Contents = pikepdf.Stream(pdf, b"q %d 0 0 %d 0 0 cm /Im0 Do Q" % (w, h))
    pdf.save(str(path))


def _render(path):
    doc = pymupdf.open(str(path))
    out = []
    for page in doc:
        pix = page.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY)
        arr = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.stride)[:, :pix.w]
        out.append(arr > 127)
    doc.close()
    return out


def _force_flate_fallback(monkeypatch):
    from krop import desky

    def no_ccitt(*a, **k):
        raise desky.Unsupported("libtiff wrote several strips")

    monkeypatch.setattr(desky, "jbig2_encode_bw", lambda bw: None)
    monkeypatch.setattr(desky, "ccitt_encode", no_ccitt)


def test_flate_fallback_plane_is_not_inverted(monkeypatch):
    from krop.desky import encode_bilevel_plane

    _force_flate_fallback(monkeypatch)
    img = _pattern()
    out = encode_bilevel_plane(img, prefer_jbig2=True)
    assert out["keys"]["Filter"] == "/FlateDecode"
    h, w = img.shape
    bits = np.unpackbits(np.frombuffer(zlib.decompress(out["data"]), np.uint8))
    bits = bits.reshape(h, -1)[:, :w]
    assert np.array_equal(bits.astype(bool), img > 127)


def test_measure_then_save_keeps_polarity_with_flate_fallback(tmp_path, monkeypatch):
    from krop import imagetarget, pdfimage

    pages = [
        (_pattern(shift=0), None, False),
        (_pattern(shift=3), [1, 0], False),
        (_pattern(shift=6), None, True),
    ]
    src = str(tmp_path / "ccitt-src.pdf")
    _write_ccitt_pdf(src, pages)
    before = _render(src)
    # Polarity is compared with how each source page renders, so /Decode
    # [1 0] and BlackIs1 pages are checked against their own appearance.
    assert len(before) == 3

    # On-demand measure of every page, as when pages are viewed or trimmed.
    doc = pymupdf.open(src)
    plan = []
    for i, page in enumerate(doc):
        xref = page.get_images()[0][0]
        imagetarget.encode_file_image(src, xref, "jbig2", 0, "")
        plan.append({"page": i + 1, "index": 0, "xref": xref, "path": src,
                     "target": "jbig2", "pending": False})
    doc.close()

    # Hard crop skips these CCITT images but rewrites the file because it
    # cropped another page, and the rewrite drops the outer Flate wrapper.
    # The stored bytes then differ from the source, so Save crops the cached
    # bitmap (here the full image, the rect recorded for a skipped image) and
    # re-encodes it.
    out = str(tmp_path / "ccitt-out.pdf")
    doc = pikepdf.open(src)
    for page in doc.pages:
        for k in page.Resources.XObject.keys():
            xo = page.Resources.XObject[k]
            raw = zlib.decompress(xo.read_raw_bytes())
            parms = xo.DecodeParms[1]
            xo.write(raw, filter=pikepdf.Name.CCITTFaxDecode, decode_parms=parms)
    doc.save(out)
    doc.close()
    rects = []
    for i, (img, _d, _b) in enumerate(pages):
        h, w = img.shape
        rects.append({"page": i + 1, "index": 0, "src_w": w, "src_h": h,
                      "rect": (0, 0, w, h)})

    _force_flate_fallback(monkeypatch)
    pdfimage.apply_targets_to_file(out, plan, crop_rects=rects)

    saved = pikepdf.open(out)
    filters = []
    for page in saved.pages:
        for k in page.Resources.XObject.keys():
            filters.append(str(page.Resources.XObject[k].Filter))
    saved.close()
    assert filters == ["/FlateDecode"] * 3, filters

    after = _render(out)
    for i, (a, b) in enumerate(zip(before, after), 1):
        assert a.shape == b.shape
        agree = float((a == b).mean())
        assert agree > 0.99, "page %d polarity differs (agree %.3f)" % (i, agree)
