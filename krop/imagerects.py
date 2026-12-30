# -*- coding: utf-8 -*-
"""Fast equivalents of Page.get_image_rects.

Page.get_image_rects decodes and hashes the image, which takes about half a
second for a large scan. The placement can be read from the content stream
instead: Page.get_image_bbox for each resource name, moved back into the
unrotated page space with the derotation matrix, checked against the image
rectangles Page.get_bboxlog reports. When the two do not line up (for
example one resource name drawn twice, or a Form XObject placed twice), the
page falls back to get_image_rects, so the result is always the same list.
"""

_TOL = 0.01


def _close(a, b):
    return all(abs(float(a[k]) - float(b[k])) <= _TOL for k in range(4))


def _fast_page_map(page):
    """{xref: [Rect]} from bboxes, or None when the check against bboxlog fails."""
    import pymupdf
    images = page.get_images(full=True) or []
    derot = page.derotation_matrix
    placed = []
    for im in images:
        try:
            box = pymupdf.Rect(page.get_image_bbox(im))
        except Exception:
            return None
        if box.is_empty or box.is_infinite or box.x1 <= box.x0 or box.y1 <= box.y0:
            continue  # listed in the resources but not drawn
        box = box * derot
        box.normalize()
        placed.append((int(im[0]), box))
    drawn = [pymupdf.Rect(item[1]) for item in (page.get_bboxlog() or [])
             if item and "image" in str(item[0])]
    if len(placed) != len(drawn):
        return None
    # Each drawn rectangle, in content order, must be one of the placements.
    # Two different images drawn at the same rectangle cannot be told apart.
    for k, (xa, ba) in enumerate(placed):
        for xb, bb in placed[k + 1:]:
            if xa != xb and _close(ba, bb):
                return None
    left = list(placed)
    out = {}
    for rect in drawn:
        for k, (xref, box) in enumerate(left):
            if _close(box, rect):
                out.setdefault(xref, []).append(pymupdf.Rect(box))
                del left[k]
                break
        else:
            return None
    return out


def _page_state(page):
    try:
        return (int(page.rotation), tuple(page.cropbox), tuple(page.mediabox))
    except Exception:
        return None


def page_image_map(page):
    """{xref: [Rect]} for every image drawn on this page, cached on the page."""
    state = _page_state(page)
    cached = getattr(page, "_kroppy_image_map", None)
    if cached is not None and cached[0] == state:
        return cached[1]
    try:
        mapping = _fast_page_map(page)
    except Exception:
        mapping = None
    if mapping is None:
        mapping = {}
        for im in page.get_images(full=True) or []:
            xref = int(im[0])
            if xref in mapping:
                continue
            try:
                mapping[xref] = list(page.get_image_rects(xref) or [])
            except Exception:
                mapping[xref] = []
        mapping = {k: v for k, v in mapping.items() if v}
        mapping["_fallback"] = True
    try:
        page._kroppy_image_map = (state, mapping)
    except Exception:
        pass
    return mapping


def image_rects(page, xref):
    """Same list as page.get_image_rects(xref).

    get_image_rects matches by pixel digest, so placements of an identical
    image stored under another xref on this page are included, in content
    order.
    """
    xref = int(xref)
    mapping = page_image_map(page)
    doc = getattr(page, "parent", None)
    same = [xref]
    if doc is not None:
        cache = getattr(page, "_kroppy_image_aliases", None)
        listed = sorted({int(im[0]) for im in (page.get_images(full=True) or [])})
        if cache is None:
            cache = _alias_groups(doc, listed)
            try:
                page._kroppy_image_aliases = cache
            except Exception:
                pass
        same = cache.get(xref) or [xref]
        if xref not in mapping and xref not in listed and len(same) <= 1:
            # Not listed here: a copy stored under another xref may be.
            same = [x for x in _same_image_xrefs(doc, xref)]
    if len(same) <= 1:
        return list(mapping.get(xref) or [])
    out = []
    for other in same:
        out.extend(mapping.get(other) or [])
    if len(same) > 1 and len(out) > 1:
        # Content order across the copies: follow the page's drawn rectangles.
        try:
            drawn = [tuple(item[1]) for item in (page.get_bboxlog() or [])
                     if item and "image" in str(item[0])]
            def rank(r):
                for k, d in enumerate(drawn):
                    if _close(d, r):
                        return k
                return len(drawn)
            out.sort(key=rank)
        except Exception:
            pass
    return out


def _raw_key(doc, xref):
    """Hash of the stored (still compressed) stream plus the image's size keys.

    get_image_rects matches images by pixel digest. Two copies of one image
    stored the same way have the same stored stream, which is cheap to hash;
    decoding every image to compare pixels took about 25 s on a 145 MB file.
    Copies stored differently (say Flate and DCT) are not recognised.
    """
    import hashlib
    try:
        raw = doc.xref_stream_raw(int(xref)) or b""
    except Exception:
        return None
    h = hashlib.md5(raw)
    for key in ("Width", "Height", "BitsPerComponent", "ImageMask"):
        try:
            h.update(repr(doc.xref_get_key(int(xref), key)).encode())
        except Exception:
            pass
    return h.hexdigest()


def _alias_groups(doc, xrefs):
    groups = {}
    for xref in xrefs:
        key = _raw_key(doc, xref)
        if key is not None:
            groups.setdefault(key, []).append(xref)
    out = {}
    for members in groups.values():
        if len(members) > 1:
            for xref in members:
                out[xref] = sorted(members)
    return out


def _doc_key(doc):
    try:
        return (len(doc), doc.name or "")
    except Exception:
        return None


def doc_xref_pages(doc):
    """{xref: [page indexes]} for images listed on each page, cached on the document."""
    key = _doc_key(doc)
    cached = getattr(doc, "_kroppy_xref_pages", None)
    if cached is not None and cached[0] == key:
        return cached[1]
    table = {}
    for i in range(len(doc)):
        try:
            images = doc[i].get_images(full=True) or []
        except Exception:
            images = []
        for im in images:
            pages = table.setdefault(int(im[0]), [])
            if i not in pages:
                pages.append(i)
    table["_aliases"] = _alias_groups(doc, [x for x in table if x != "_aliases"])
    try:
        doc._kroppy_xref_pages = (key, table)
    except Exception:
        pass
    return table


def _same_image_xrefs(doc, xref):
    table = doc_xref_pages(doc)
    return table.get("_aliases", {}).get(int(xref)) or [int(xref)]


def find_placement(doc, xref):
    """(page index, first Rect) of xref, like scanning pages with get_image_rects.

    get_image_rects matches images by their pixel digest, so a copy of the
    same image stored under another xref counts too. Copies are recognised
    by an identical stored stream. Returns (0, None) when not drawn anywhere.
    """
    xref = int(xref)
    table = doc_xref_pages(doc)
    same = _same_image_xrefs(doc, xref)
    pages = set()
    known = False
    for x in same:
        if x in table:
            known = True
            pages.update(table[x])
    for i in (sorted(pages) if known else range(len(doc))):
        try:
            rects = image_rects(doc[i], xref)
        except Exception:
            rects = []
        if rects:
            return i, rects[0]
    return 0, None
