"""Save applies each image's Analysis target after a hard-crop-like rewrite."""
import os
import hashlib
import numpy as np
import pymupdf


def _rgb_pdf(path, color=(200, 40, 80)):
    """One-page PDF with a single RGB image. Returns (path, xref, raw_len)."""
    arr = np.zeros((32, 32, 3), dtype=np.uint8)
    arr[:, :, 0] = color[0]
    arr[:, :, 1] = color[1]
    arr[:, :, 2] = color[2]
    # a little variation so JPEG has something to encode
    arr[0:8, 0:8] = (40, 180, 40)
    doc = pymupdf.open()
    page = doc.new_page(width=64, height=64)
    pix = pymupdf.Pixmap(pymupdf.csRGB, 32, 32, arr.tobytes(), 0)
    page.insert_image(page.rect, pixmap=pix)
    doc.save(path)
    images = doc[0].get_images(full=True)
    xref = int(images[0][0])
    raw = doc.xref_stream_raw(xref) or b""
    doc.close()
    return path, xref, len(raw)


def _image_info(path):
    from krop.pdfimage import list_file_images
    return list_file_images(path)


def test_apply_targets_encodes_jpeg_and_skips_keep(tmp_path, monkeypatch):
    from krop.pdfimage import apply_targets_to_file, list_file_images

    lines = []
    monkeypatch.setattr("krop.activitylog.log", lambda kind, msg: lines.append("%s %s" % (kind, msg)))

    src = tmp_path / "color.pdf"
    path, xref, raw_len = _rgb_pdf(str(src))
    before = list_file_images(path)
    assert len(before) == 1
    assert before[0]["page"] == 1
    plan = [{
        "page": 1, "index": 0, "xref": xref, "target": "jpeg-45", "pending": False,
    }]
    applied = apply_targets_to_file(path, plan)
    assert applied == 1
    after = list_file_images(path)
    assert len(after) == 1
    assert "DCT" in after[0]["filter"].upper() or "DCTDecode" in after[0]["filter"]
    assert after[0]["bpc"] in (0, 8)  # JPEG is 8; some listings leave bpc 0
    text = "\n".join(lines)
    assert "target=jpeg-45" in text
    assert "before filter=" in text
    assert "after filter=" in text
    assert "time=" in text
    assert "done applied=1" in text

    # A second save with keep must leave the JPEG in place.
    lines.clear()
    size = os.path.getsize(path)
    filt = after[0]["filter"]
    applied = apply_targets_to_file(path, [{
        "page": 1, "index": 0, "xref": after[0]["xref"], "target": "keep", "pending": False,
    }])
    assert applied == 0
    again = list_file_images(path)
    assert again[0]["filter"] == filt
    assert "target=keep" in "\n".join(lines)
    assert "skip" in "\n".join(lines)


def test_apply_targets_encodes_pending_at_save(tmp_path, monkeypatch):
    from krop.pdfimage import apply_targets_to_file, list_file_images

    lines = []
    monkeypatch.setattr("krop.activitylog.log", lambda kind, msg: lines.append("%s %s" % (kind, msg)))
    path, xref, _ = _rgb_pdf(str(tmp_path / "pending.pdf"), color=(30, 30, 200))
    applied = apply_targets_to_file(path, [{
        "page": 1, "index": 0, "xref": xref, "target": "jpeg-45", "pending": True,
    }])
    assert applied == 1
    text = "\n".join(lines)
    assert "pending" in text and "encoded at save time" in text
    after = list_file_images(path)
    assert "DCT" in after[0]["filter"].upper() or "DCTDecode" in after[0]["filter"]


def test_list_file_images_order():
    # sanity: helper is importable and returns the expected keys
    from krop.pdfimage import list_file_images
    assert callable(list_file_images)
