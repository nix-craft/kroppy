# -*- coding: utf-8 -*-
"""Find and redact text that matches a regex, for the Text group.

SYNC NOTE: page_lines, union, and find_page_hits are copies of the same
functions in desky-scan-tools/pdf-regex-strip.py, and redact_doc repeats
that script's strip step (whole line or match only, add_redact_annot then
apply_redactions with images left alone and line art untouched).
redact_file calls redact_doc, then saves. Any change to the matching or
redaction logic here MUST also be made in the standalone script, and the
other way round. Only the command line, OCR, metadata, and "other places"
scan are left out. kroppy-only: redact_doc (in-memory, no save) and the
optional pages= argument.
"""
import os
import re
import time

import pymupdf


def page_lines(page):
    """Return list of (text, [char_rect or None], line_rect)."""
    lines = []
    d = page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)
    for b in d["blocks"]:
        if b.get("type") != 0: continue
        for ln in b["lines"]:
            txt, boxes = [], []
            for sp in ln["spans"]:
                for ch in sp["chars"]:
                    txt.append(ch["c"]); boxes.append(pymupdf.Rect(ch["bbox"]))
            if txt:
                lines.append(("".join(txt), boxes, pymupdf.Rect(ln["bbox"])))
    return lines

def union(boxes):
    r = pymupdf.Rect()
    for b in boxes:
        if b is not None and not b.is_empty: r |= b
    return r

def find_page_hits(page, rx, span):
    """Yield dicts: text, line, rect(match), linerect."""
    lines = page_lines(page)
    hits = []
    if not span:
        for txt, boxes, lr in lines:
            for m in rx.finditer(txt):
                if m.end() == m.start(): continue
                hits.append(dict(text=m.group(0), line=txt, rects=[union(boxes[m.start():m.end()])], lines=[lr]))
    else:
        joined, boxes, owner = [], [], []
        for i, (txt, bx, lr) in enumerate(lines):
            if i: joined.append("\n"); boxes.append(None); owner.append(None)
            joined.append(txt); boxes.extend(bx); owner.extend([i] * len(bx))
        s = "".join(joined)
        for m in rx.finditer(s):
            if m.end() == m.start(): continue
            idx = sorted({owner[k] for k in range(m.start(), m.end()) if owner[k] is not None})
            rects = [union([boxes[k] for k in range(m.start(), m.end()) if owner[k] == i]) for i in idx]
            hits.append(dict(text=m.group(0), line=" | ".join(lines[i][0] for i in idx),
                             rects=rects, lines=[lines[i][2] for i in idx]))
    return hits


def compile_pattern(pattern, ignore_case=False):
    flags = re.IGNORECASE if ignore_case else 0
    return re.compile(pattern, flags)


def find_matches(path, pattern, ignore_case=False, whole_line=True, doc=None):
    """Find matches in the page text of path.

    Returns {"count": N, "pages": {page_index: [(x0, y0, x1, y1), ...]},
    "ms": ms}. Rectangles are the whole line when whole_line, otherwise only
    the matched characters, in the same unrotated page space as the script.
    Raises re.error for a bad pattern.
    """
    t0 = time.perf_counter()
    rx = compile_pattern(pattern, ignore_case)
    own = doc is None
    if own:
        doc = pymupdf.open(path)
    pages = {}
    count = 0
    try:
        for p in range(doc.page_count):
            rects = []
            for h in find_page_hits(doc[p], rx, False):
                count += 1
                for r in (h["lines"] if whole_line else h["rects"]):
                    if r.is_empty:
                        continue
                    rects.append((r.x0, r.y0, r.x1, r.y1))
            if rects:
                pages[p] = rects
    finally:
        if own:
            doc.close()
    return {"count": count, "pages": pages, "ms": (time.perf_counter() - t0) * 1000.0}


def redact_doc(doc, pattern, ignore_case=False, whole_line=True, pages=None):
    """Truly redact matches in an open pymupdf document, in memory.

    Same strip step as pdf-regex-strip.py: no fill box, images left alone,
    line art untouched. Does not save or change any file. ``pages`` is an
    optional set of 0-based page indices; None means every page.
    """
    t0 = time.perf_counter()
    rx = compile_pattern(pattern, ignore_case)
    nred = 0
    npages = 0
    wanted = None if pages is None else set(pages)
    for p in range(doc.page_count):
        if wanted is not None and p not in wanted:
            continue
        page = doc[p]
        hits = find_page_hits(page, rx, False)
        if not hits:
            continue
        npages += 1
        for h in hits:
            for r in (h["lines"] if whole_line else h["rects"]):
                if r.is_empty:
                    continue
                page.add_redact_annot(r, fill=False)
                nred += 1
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_NONE,
            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    return {"areas": nred, "pages": npages, "ms": (time.perf_counter() - t0) * 1000.0}


def redact_file(path, pattern, ignore_case=False, whole_line=True, pages=None):
    """Truly redact matches in the PDF at path, in place via a temp file.

    ``path`` is a file kroppy just wrote, never the source. Same strip step
    as pdf-regex-strip.py: no fill box, images left alone, line art untouched.
    """
    t0 = time.perf_counter()
    doc = pymupdf.open(path)
    try:
        res = redact_doc(doc, pattern, ignore_case=ignore_case,
                         whole_line=whole_line, pages=pages)
        tmp = path + ".pdfrx-tmp"
        doc.save(tmp, garbage=3, deflate=True)
    finally:
        doc.close()
    os.replace(tmp, path)
    res["ms"] = (time.perf_counter() - t0) * 1000.0
    return res
