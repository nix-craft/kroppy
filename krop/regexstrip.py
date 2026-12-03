# -*- coding: utf-8 -*-
"""Find and redact text that matches a regex, for the Text group.

SYNC NOTE: page_lines, union, find_page_hits, and the strip step
(rewrite_page_hits) are copies of the same logic in
desky-scan-tools/pdf-regex-strip.py. Matches are removed by rewriting
Tj/TJ/'/" operators so only the matched characters are dropped, with a
TJ width adjustment so the rest of the line stays put. apply_redactions
is not used: a redaction box also removes every other glyph whose font
bbox intersects it, including a line of text or music below the match.
redact_file calls redact_doc, then saves. Any change to the matching or
redaction logic here MUST also be made in the standalone script, and the
other way round. Only the command line, OCR, metadata, and "other places"
scan are left out. kroppy-only: redact_doc (in-memory, no save), the
optional pages= argument, and the inspect details used for the run log.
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
    """Yield dicts: text, line, rect(match), linerect, start, end."""
    lines = page_lines(page)
    hits = []
    if not span:
        for txt, boxes, lr in lines:
            for m in rx.finditer(txt):
                if m.end() == m.start(): continue
                advance = ((boxes[m.end()].x0 if m.end() < len(boxes) else boxes[m.end() - 1].x1)
                           - boxes[m.start()].x0)
                hits.append(dict(text=m.group(0), line=txt, start=m.start(), end=m.end(),
                                 advance=advance,
                                 rects=[union(boxes[m.start():m.end()])], lines=[lr]))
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
                             start=m.start(), end=m.end(),
                             rects=rects, lines=[lines[i][2] for i in idx]))
    return hits


def compile_pattern(pattern, ignore_case=False):
    flags = re.IGNORECASE if ignore_case else 0
    return re.compile(pattern, flags)



# ---- Content-stream rewrite (shared with pdf-regex-strip.py) ------------

_IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _matmul(m1, m2):
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
            a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
            a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)


def _origin(ctm, tm):
    a, b, c, d, e, f = _matmul(ctm, tm)
    return e, f


def _horiz_scale(ctm, tm, font_size, tz=100.0):
    """User-space width of one text-space unit, including font size and Tz."""
    a, b, c, d, e, f = _matmul(ctm, tm)
    tm_scale = (a * a + b * b) ** 0.5
    size = font_size if font_size else 1.0
    return tm_scale * size * ((tz / 100.0) if tz else 1.0)


def _to_page_xy(page, x, y):
    p = pymupdf.Point(x, y) * page.transformation_matrix
    return p.x, p.y


def _str_bytes(obj):
    try:
        return bytes(obj)
    except Exception:
        return str(obj).encode("latin-1", errors="replace")


def _decode_text(obj):
    data = _str_bytes(obj)
    if len(data) >= 2 and data[0] == 0xFE and data[1] == 0xFF:
        return data[2:].decode("utf-16-be", errors="replace")
    if (len(data) >= 2 and len(data) % 2 == 0 and data[0] == 0
            and all(data[i] == 0 for i in range(0, min(len(data), 8), 2))):
        return data.decode("utf-16-be", errors="replace")
    return data.decode("latin-1", errors="replace")


def _is_number(item):
    if isinstance(item, (int, float)):
        return True
    try:
        from pikepdf import String
    except Exception:
        String = ()
    if isinstance(item, (bytes, str)) or (String and isinstance(item, String)):
        return False
    if "String" in type(item).__name__:
        return False
    try:
        float(item)
        return True
    except Exception:
        return False


def _page_stream_bytes(page):
    """Decompressed contents of every stream on the page, concatenated."""
    xrefs = page.get_contents() or []
    parts = []
    for xref in xrefs:
        data = page.parent.xref_stream(xref)
        if data:
            parts.append(data)
    return b"\n".join(parts)


def _parse_ops(data):
    from pikepdf import Pdf, parse_content_stream
    pdf = Pdf.new()
    stream = pdf.make_stream(data)
    ops = list(parse_content_stream(stream))
    return pdf, ops


def _walk_text_ops(ops, page):
    """Yield each text-showing operator with its origin in page (rawdict) space."""
    stack = [_IDENT]
    ctm = _IDENT
    tm = _IDENT
    leading = 0.0
    font, size, tz = "", 1.0, 100.0
    for i, (operands, op) in enumerate(ops):
        name = str(op)
        if name == "q":
            stack.append(ctm)
        elif name == "Q":
            ctm = stack.pop() if stack else _IDENT
            if not stack:
                stack = [_IDENT]
        elif name == "cm" and len(operands) >= 6:
            a, b, c, d, e, f = [float(x) for x in operands[:6]]
            ctm = _matmul(ctm, (a, b, c, d, e, f))
        elif name == "BT":
            tm = _IDENT
        elif name == "Tm" and len(operands) >= 6:
            a, b, c, d, e, f = [float(x) for x in operands[:6]]
            tm = (a, b, c, d, e, f)
        elif name in ("Td", "TD") and len(operands) >= 2:
            tx, ty = float(operands[0]), float(operands[1])
            if name == "TD":
                leading = -ty
            tm = _matmul(tm, (1, 0, 0, 1, tx, ty))
        elif name == "TL" and operands:
            leading = float(operands[0])
        elif name == "T*":
            tm = _matmul(tm, (1, 0, 0, 1, 0, -leading))
        elif name == "Tz" and operands:
            tz = float(operands[0])
        elif name == "Tf" and len(operands) >= 2:
            font, size = str(operands[0]), float(operands[1])
        elif name in ("Tj", "TJ", "'", '"'):
            if name in ("'", '"'):
                tm = _matmul(tm, (1, 0, 0, 1, 0, -leading))
            if name == "TJ":
                try:
                    seq = list(operands[0])
                except Exception:
                    seq = [operands[0]] if operands else []
                text = "".join(_decode_text(item) for item in seq if not _is_number(item))
            else:
                text = _decode_text(operands[-1] if operands else "")
            ux, uy = _origin(ctm, tm)
            px, py = _to_page_xy(page, ux, uy)
            scale = _horiz_scale(ctm, tm, size, tz)
            if scale <= 0:
                scale = 1.0
            yield dict(index=i, op=name, text=text, page_x=px, page_y=py,
                       scale=scale, font=font, size=size)


def _fmt_box(box):
    return "[%.2f,%.2f,%.2f,%.2f]" % (box[0], box[1], box[2], box[3])


def inspect_hit_ops(page, hits):
    """For each hit, the matching content-stream text operator(s), if any.

    Read-only: does not change the page. Used to log Find results.
    """
    details = []
    xrefs = page.get_contents()
    ops_info = []
    keeper = None
    if xrefs:
        data = _page_stream_bytes(page)
        try:
            keeper, ops = _parse_ops(data)
            ops_info = list(_walk_text_ops(ops, page))
        except Exception:
            ops_info = []
    for h in hits:
        boxes = h.get("rects") or []
        box = boxes[0] if boxes else h["lines"][0]
        rec = {
            "text": h["text"],
            "line": h["line"],
            "box": (box.x0, box.y0, box.x1, box.y1),
            "ops": [],
        }
        lr = h["lines"][0] if h.get("lines") else box
        for info in ops_info:
            if h["text"] not in info["text"] and h["line"] not in info["text"]:
                if not (info["text"] and info["text"] in h["line"]):
                    continue
            if not (lr.y0 - 4 <= info["page_y"] <= lr.y1 + 4):
                continue
            rec["ops"].append({
                "op": info["op"],
                "font": info["font"],
                "size": info["size"],
                "text": info["text"],
                "x": info["page_x"],
                "y": info["page_y"],
            })
        details.append(rec)
    del keeper
    return details


def _needle_and_span(info_text, hit, whole_line):
    """Return (start, end, removed_text) in info_text, or None."""
    if whole_line:
        line = hit["line"]
        if line and line in info_text:
            start = info_text.find(line)
            return start, start + len(line), line
        if info_text and (info_text in line or info_text.strip() == line.strip()):
            return 0, len(info_text), info_text
        return None
    needle = hit["text"]
    if needle and needle in info_text:
        start = info_text.find(needle)
        return start, start + len(needle), needle
    # Same length, 1 byte per char: splice by the line offsets.
    line = hit["line"]
    start, end = hit.get("start"), hit.get("end")
    if (start is not None and end is not None
            and len(info_text) == len(line) and 0 <= start < end <= len(info_text)):
        return start, end, info_text[start:end]
    return None


def rewrite_page_hits(page, hits, whole_line=False):
    """Drop only the matched characters from Tj/TJ/'/\" on this page.

    Returns a list of log records. The page's content stream is updated
    in memory; the caller saves if needed.
    """
    from pikepdf import Operator, String, Array, unparse_content_stream

    xrefs = page.get_contents()
    if not xrefs:
        return []
    data = _page_stream_bytes(page)
    try:
        keeper, ops = _parse_ops(data)
    except Exception as err:
        return [{"error": "parse failed: %s" % err}]
    used = set()
    records = []
    for h in hits:
        boxes = (h["lines"] if whole_line else h["rects"]) or []
        box = boxes[0] if boxes else None
        if box is None or box.is_empty:
            continue
        lr = h["lines"][0]
        chosen = None
        span = None
        for info in _walk_text_ops(ops, page):
            if info["index"] in used:
                continue
            if not (lr.y0 - 4 <= info["page_y"] <= lr.y1 + 4):
                continue
            span = _needle_and_span(info["text"], h, whole_line)
            if span is None:
                continue
            chosen = info
            break
        if not chosen:
            records.append({
                "error": "no matching text operator",
                "text": h.get("text"),
                "box": (box.x0, box.y0, box.x1, box.y1),
            })
            continue
        start, end, removed = span
        pre, suf = chosen["text"][:start], chosen["text"][end:]
        if whole_line:
            width = lr.x1 - lr.x0
        else:
            width = h.get("advance")
            if not width:
                width = box.x1 - box.x0
        scale = chosen["scale"] or 1.0
        tj = -1000.0 * width / scale
        items = []
        if pre:
            items.append(String(pre.encode("latin-1", errors="replace")))
        if abs(tj) > 0.01:
            items.append(round(tj, 3))
        if suf:
            items.append(String(suf.encode("latin-1", errors="replace")))
        if not items:
            items.append(String(b""))
        ops[chosen["index"]] = ([Array(items)], Operator("TJ"))
        if not pre and not suf:
            used.add(chosen["index"])
        records.append({
            "op": chosen["op"],
            "font": chosen["font"],
            "size": chosen["size"],
            "removed": removed,
            "kept": pre + suf,
            "tj": round(tj, 3),
            "box": (box.x0, box.y0, box.x1, box.y1),
            "before": chosen["text"],
            "x": chosen["page_x"],
            "y": chosen["page_y"],
        })
    new = bytes(unparse_content_stream(ops))
    del keeper
    page.parent.update_stream(xrefs[0], new)
    for xref in xrefs[1:]:
        page.parent.update_stream(xref, b"")
    return records


def find_matches(path, pattern, ignore_case=False, whole_line=True, doc=None):
    """Find matches in the page text of path.

    Returns {"count": N, "pages": {page_index: [(x0, y0, x1, y1), ...]},
    "ms": ms, "hits": {page_index: [detail, ...]}}. Rectangles are the
    whole line when whole_line, otherwise only the matched characters, in
    the same unrotated page space as the script.
    Raises re.error for a bad pattern.
    """
    t0 = time.perf_counter()
    rx = compile_pattern(pattern, ignore_case)
    own = doc is None
    if own:
        doc = pymupdf.open(path)
    pages = {}
    hit_details = {}
    count = 0
    try:
        for p in range(doc.page_count):
            page_hits = find_page_hits(doc[p], rx, False)
            rects = []
            for h in page_hits:
                count += 1
                for r in (h["lines"] if whole_line else h["rects"]):
                    if r.is_empty:
                        continue
                    rects.append((r.x0, r.y0, r.x1, r.y1))
            if rects:
                pages[p] = rects
                hit_details[p] = inspect_hit_ops(doc[p], page_hits)
    finally:
        if own:
            doc.close()
    return {"count": count, "pages": pages, "hits": hit_details,
            "ms": (time.perf_counter() - t0) * 1000.0}


def redact_doc(doc, pattern, ignore_case=False, whole_line=True, pages=None):
    """Remove matches in an open pymupdf document, in memory.

    Rewrites text-showing operators so only the matched characters go.
    Images and line art are left alone. Does not save or change any file.
    ``pages`` is an optional set of 0-based page indices; None means every
    page.
    """
    t0 = time.perf_counter()
    rx = compile_pattern(pattern, ignore_case)
    nred = 0
    npages = 0
    records = []
    wanted = None if pages is None else set(pages)
    for p in range(doc.page_count):
        if wanted is not None and p not in wanted:
            continue
        page = doc[p]
        hits = find_page_hits(page, rx, False)
        if not hits:
            continue
        recs = rewrite_page_hits(page, hits, whole_line=whole_line)
        n = sum(1 for r in recs if "removed" in r)
        if n:
            npages += 1
            nred += n
        for rec in recs:
            rec["page"] = p
            records.append(rec)
    return {"areas": nred, "pages": npages, "log": records,
            "ms": (time.perf_counter() - t0) * 1000.0}


def redact_file(path, pattern, ignore_case=False, whole_line=True, pages=None):
    """Remove matches in the PDF at path, in place via a temp file.

    ``path`` is a file kroppy just wrote, never the source.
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
