"""Flatten vector fill/stroke colors in a PDF to DeviceGray black (or keep white).

Walks page content streams, Form XObjects, tiling-pattern paint streams,
annotation appearance streams and Type 3 glyph procs.  Each stream is
rewritten at most once.  Non-white fill/stroke colors become DeviceGray 0
(black); colors whose luminance is >= --white-threshold (default 0.95) stay
white so knockouts and paper-colored fills are not blackened.  Use
--no-keep-white to force every color, including white, to black.

Color-space setters (cs/CS) are replaced with /DeviceGray, and g/G, rg/RG,
k/K, sc/SC, scn/SCN are rewritten to 0 g / 1 g (or G for stroke).
Pattern color spaces and scn/SCN pattern paints are left unchanged and
reported.  Shading paints (sh) and images are left unchanged and counted.

Usage: pdf-to-black.py SOURCE.pdf OUTPUT.pdf [--keep-white]
                         [--no-keep-white] [--white-threshold T]
                         [--no-type3] [-q]
"""
# SYNC NOTE: this module is a copy of desky-scan-tools/pdf-to-black.py
# (everything above main(), commit 7ff95a3, plus the fix for page Contents that is an array). Any change to the color logic
# here MUST also be made in that standalone script, and the other way round.
# Only the command line (main) is left out; kroppy calls flatten_pdf().

import argparse, os, sys, zlib
import pikepdf
from pikepdf import Name, Operator

N = Name

FILL_OPS = {"g", "rg", "k", "sc", "scn"}
STROKE_OPS = {"G", "RG", "K", "SC", "SCN"}
GRAY_OP = {"g": "g", "rg": "g", "k": "g", "sc": "g", "scn": "g",
           "G": "G", "RG": "G", "K": "G", "SC": "G", "SCN": "G"}


def _f(x):
    return float(x)

def _nums(operands):
    out = []
    for x in operands:
        if isinstance(x, Name):
            break
        try:
            out.append(_f(x))
        except (TypeError, ValueError):
            break
    return out

def _lum_rgb(r, g, b):
    return 0.2126 * r + 0.7152 * g + 0.0722 * b

def _cmyk_lum(c, m, y, k):
    r, g, b = 1 - min(1, c + k), 1 - min(1, m + k), 1 - min(1, y + k)
    return _lum_rgb(r, g, b)


def _kind_of(cs, stack):
    """Return ('gray',), ('rgb',), ('cmyk',), ('lab',), ('indexed', base, table, hival, n),
    ('pattern',), ('sep',), ('unknown',) after following names and ICC / Alternate."""
    if cs is None:
        return ("gray",)
    if isinstance(cs, Name):
        if cs == N.DeviceGray or cs == N.CalGray:
            return ("gray",)
        if cs == N.DeviceRGB or cs == N.CalRGB:
            return ("rgb",)
        if cs == N.DeviceCMYK:
            return ("cmyk",)
        if cs == N.Lab:
            return ("lab",)
        if cs == N.Pattern:
            return ("pattern",)
        for res in stack:
            if res is None or "/ColorSpace" not in res:
                continue
            d = res.ColorSpace
            if cs in d:
                return _kind_of(d[cs], stack)
        return ("unknown",)
    if isinstance(cs, pikepdf.Array) and len(cs) >= 1:
        tag = cs[0]
        if tag == N.ICCBased:
            icc = cs[1]
            n = int(icc.N) if "/N" in icc else None
            alt = icc.get("/Alternate")
            if n == 1 or alt in (N.DeviceGray, N.CalGray):
                return ("gray",)
            if n == 3 or alt in (N.DeviceRGB, N.CalRGB):
                return ("rgb",)
            if n == 4 or alt == N.DeviceCMYK:
                return ("cmyk",)
            if alt is not None:
                return _kind_of(alt, stack)
            return ("unknown",)
        if tag == N.CalGray:
            return ("gray",)
        if tag == N.CalRGB:
            return ("rgb",)
        if tag == N.Lab:
            return ("lab",)
        if tag == N.Indexed:
            base = cs[1]
            hival = int(cs[2])
            lookup = cs[3]
            table = bytes(lookup.read_bytes()) if isinstance(lookup, pikepdf.Stream) else bytes(lookup)
            bk = _kind_of(base, stack)
            ncomp = {"gray": 1, "rgb": 3, "cmyk": 4, "lab": 3}.get(bk[0], 1)
            return ("indexed", bk, table, hival, ncomp)
        if tag == N.Pattern:
            return ("pattern",)
        if tag in (N.Separation, N.DeviceN):
            return ("sep",)
    return ("unknown",)


def _indexed_comps(kind, index):
    _, base, table, hival, ncomp = kind
    i = max(0, min(int(round(index)), hival))
    off = i * ncomp
    if off + ncomp > len(table):
        return None
    return [table[off + j] / 255.0 for j in range(ncomp)], base


def luminance(kind, operands):
    """Return luminance in 0..1, or None if it cannot be resolved (caller -> black)."""
    vals = _nums(operands)
    k = kind[0]
    if k == "pattern":
        return None
    if k == "indexed":
        if not vals:
            return None
        got = _indexed_comps(kind, vals[0])
        if got is None:
            return None
        comps, base = got
        return luminance(base, comps)
    if k == "sep":
        if not vals or max(abs(v) for v in vals) < 1e-6:
            return 1.0
        return 0.0
    if k == "gray":
        return vals[0] if vals else None
    if k == "rgb":
        return _lum_rgb(*vals[:3]) if len(vals) >= 3 else None
    if k == "cmyk":
        return _cmyk_lum(*vals[:4]) if len(vals) >= 4 else None
    if k == "lab":
        return (vals[0] / 100.0) if vals else None
    return None


def _trailing_pattern(operands):
    return bool(operands) and isinstance(operands[-1], Name)


def _gray_operand(keep_white, thresh, lum):
    if keep_white and lum is not None and lum >= thresh:
        return 1
    return 0


def rewrite_ops(instructions, stack, keep_white, thresh):
    fill_cs, stroke_cs = ("gray",), ("gray",)
    saved = []
    out = []
    st = dict(changed=0, cs=0, fill=0, stroke=0, kept_white=0,
              pattern_left=0, shading_left=0, unresolved=0)
    for operands, operator in instructions:
        op = str(operator)
        if op == "q":
            saved.append((fill_cs, stroke_cs))
            out.append((operands, operator))
            continue
        if op == "Q":
            if saved:
                fill_cs, stroke_cs = saved.pop()
            out.append((operands, operator))
            continue
        if op in ("cs", "CS"):
            kind = _kind_of(operands[0] if operands else N.DeviceGray, stack)
            if kind[0] == "pattern":
                if op == "cs":
                    fill_cs = kind
                else:
                    stroke_cs = kind
                out.append((operands, operator))
                st["pattern_left"] += 1
                continue
            if op == "cs":
                fill_cs = kind
            else:
                stroke_cs = kind
            new = ([N.DeviceGray], Operator(op))
            if not (len(operands) == 1 and operands[0] == N.DeviceGray):
                st["changed"] += 1
                st["cs"] += 1
            out.append(new)
            continue
        if op in FILL_OPS or op in STROKE_OPS:
            is_fill = op in FILL_OPS
            implied = {"g": ("gray",), "G": ("gray",), "rg": ("rgb",), "RG": ("rgb",),
                       "k": ("cmyk",), "K": ("cmyk",)}
            if op in implied:
                kind = implied[op]
                if is_fill:
                    fill_cs = kind
                else:
                    stroke_cs = kind
            else:
                kind = fill_cs if is_fill else stroke_cs
            if kind[0] == "pattern" or (op in ("scn", "SCN") and _trailing_pattern(operands)):
                out.append((operands, operator))
                st["pattern_left"] += 1
                continue
            lum = luminance(kind, operands)
            if lum is None and kind[0] != "gray":
                st["unresolved"] += 1
            gray = _gray_operand(keep_white, thresh, lum)
            new_op = GRAY_OP[op]
            already = (op == new_op and len(operands) == 1 and not isinstance(operands[0], Name)
                       and abs(_f(operands[0]) - gray) < 1e-9)
            if already:
                out.append((operands, operator))
                continue
            out.append(([gray], Operator(new_op)))
            st["changed"] += 1
            st[("fill" if is_fill else "stroke")] += 1
            if gray == 1:
                st["kept_white"] += 1
            continue
        if op == "sh":
            st["shading_left"] += 1
        out.append((operands, operator))
    return out, st


def _write_stream(obj, data):
    if "/DecodeParms" in obj:
        del obj["/DecodeParms"]
    obj.write(zlib.compress(data), filter=N.FlateDecode)


def _page_contents_write(pdf, page, data):
    c = page.get("/Contents")
    if c is None or isinstance(c, pikepdf.Array):
        stream = pdf.make_stream(b"")
        stream.write(zlib.compress(data), filter=N.FlateDecode)
        page.Contents = stream
    else:
        _write_stream(c, data)


def _res_stack(res, parent):
    if res is None:
        return parent
    return (res,) + tuple(r for r in parent if r is not res)


def _iter_xo_and_patterns(res):
    if res is None:
        return
    if "/XObject" in res:
        for name, xo in res.XObject.items():
            yield "xo", name, xo
    if "/Pattern" in res:
        for name, pat in res.Pattern.items():
            yield "pattern", name, pat
    if "/Font" in res:
        for name, font in res.Font.items():
            yield "font", name, font


def _appearance_streams(annot):
    ap = annot.get("/AP")
    if ap is None:
        return
    for key in ("/N", "/R", "/D"):
        if key not in ap:
            continue
        val = ap[key]
        if isinstance(val, pikepdf.Stream):
            yield f"AP{key}", val
        elif isinstance(val, pikepdf.Dictionary):
            for n, v in val.items():
                if isinstance(v, pikepdf.Stream):
                    yield f"AP{key}{n}", v


def flatten_pdf(pdf, keep_white=True, thresh=0.95, type3=True, pages=None, dry_run=False):
    """Rewrite color operators in pdf (in place). Return (reports, totals).

    ``pages`` (kroppy) is a sequence of 0-based page indices, or None for
    every page. ``dry_run`` (kroppy) parses and counts but does not write.
    The standalone pdf-to-black.py always flattens every page and always writes.
    """
    seen = set()
    reports = []
    images = 0
    shadings = 0

    def do_stream(label, obj, stack, parse_src=None):
        nonlocal images
        try:
            og = obj.objgen
        except Exception:
            og = None
        if og is not None and og in seen:
            return
        if og is not None:
            seen.add(og)
        src = parse_src if parse_src is not None else obj
        try:
            instr = pikepdf.parse_content_stream(src)
        except Exception as e:
            reports.append((label, None, f"parse failed: {e}"))
            return
        new, st = rewrite_ops(instr, stack, keep_white, thresh)
        if st["changed"] and not dry_run:
            data = pikepdf.unparse_content_stream(new)
            if parse_src is not None:
                _page_contents_write(pdf, obj, data)
            else:
                _write_stream(obj, data)
        reports.append((label, st, None))
        # nested resources
        res = None
        if parse_src is not None:
            res = obj.get("/Resources")
        elif isinstance(obj, pikepdf.Stream) or isinstance(obj, pikepdf.Dictionary):
            res = obj.get("/Resources") if "/Resources" in obj else None
        walk_res(res, stack, label)

    def walk_res(res, parent, label):
        nonlocal images, shadings
        if res is None:
            return
        if "/Shading" in res:
            try:
                shadings += len(list(res.Shading.keys()))
            except Exception:
                shadings += 1
        stack = _res_stack(res, parent)
        for kind, name, obj in _iter_xo_and_patterns(res):
            if kind == "xo":
                sub = obj.get("/Subtype")
                if sub == N.Image:
                    try:
                        og = obj.objgen
                    except Exception:
                        og = id(obj)
                    if og not in seen:
                        seen.add(og)
                        images += 1
                    continue
                if sub == N.Form:
                    do_stream(f"{label} form {name}", obj, stack)
            elif kind == "pattern":
                ptype = obj.get("/PatternType")
                if ptype == 1 and isinstance(obj, pikepdf.Stream):
                    do_stream(f"{label} tiling {name}", obj, stack)
                elif ptype == 2:
                    reports.append((f"{label} shading-pattern {name}",
                                    dict(changed=0, cs=0, fill=0, stroke=0, kept_white=0,
                                         pattern_left=0, shading_left=1, unresolved=0), None))
            elif kind == "font" and type3 and obj.get("/Subtype") == N.Type3 and "/CharProcs" in obj:
                fres = obj.get("/Resources")
                fstack = _res_stack(fres, stack) if fres is not None else stack
                for gn, proc in obj.CharProcs.items():
                    if isinstance(proc, pikepdf.Stream):
                        do_stream(f"{label} type3 {name} {gn}", proc, fstack)

    wanted = None if pages is None else set(pages)
    for i, page in enumerate(pdf.pages, 1):
        if wanted is not None and (i - 1) not in wanted:
            continue
        stack = _res_stack(page.get("/Resources"), ())
        if page.get("/Contents") is not None:
            do_stream(f"page {i}", page, stack, parse_src=page)
        else:
            walk_res(page.get("/Resources"), (), f"page {i}")
        annots = page.get("/Annots")
        if annots:
            for j, annot in enumerate(annots, 1):
                for aname, ap in _appearance_streams(annot):
                    ares = ap.get("/Resources") if "/Resources" in ap else None
                    do_stream(f"page {i} annot {j} {aname}", ap, _res_stack(ares, stack))

    totals = dict(changed=0, cs=0, fill=0, stroke=0, kept_white=0,
                  pattern_left=0, shading_left=0, unresolved=0,
                  images=images, streams_changed=0)
    for label, st, err in reports:
        if not st:
            continue
        for k in ("changed", "cs", "fill", "stroke", "kept_white", "pattern_left",
                  "shading_left", "unresolved"):
            totals[k] += st[k]
        if st["changed"]:
            totals["streams_changed"] += 1
    # resource /Shading counts are in addition to sh operators already tallied
    # (do not double-count; shadings-left in totals already includes 'sh' ops)
    totals["shading_dicts"] = shadings
    return reports, totals


def _fmt(st):
    bits = [f"{st['changed']} ops rewritten (cs {st['cs']}, fill {st['fill']}, stroke {st['stroke']})"]
    if st["kept_white"]:
        bits.append(f"kept white {st['kept_white']}")
    if st["pattern_left"]:
        bits.append(f"patterns left {st['pattern_left']}")
    if st["shading_left"]:
        bits.append(f"shadings left {st['shading_left']}")
    if st["unresolved"]:
        bits.append(f"unresolved->black {st['unresolved']}")
    return "; ".join(bits)


def flatten_file(path, keep_white=True, thresh=0.95, type3=True, pages=None):
    """Flatten vector colors in the PDF at path, in place (via a temp file).

    ``path`` is a file kroppy just wrote, never the source. Returns a dict
    with the script's totals and a one-line summary. ``pages`` (kroppy) limits
    the rewrite to those 0-based page indices; the standalone script has no
    such filter.
    """
    import time
    t0 = time.perf_counter()
    tmp = path + ".toblack-tmp"
    pdf = pikepdf.open(path)
    try:
        reports, tot = flatten_pdf(pdf, keep_white=keep_white, thresh=thresh,
                                   type3=type3, pages=pages)
        pdf.save(tmp, deterministic_id=True)
    finally:
        pdf.close()
    os.replace(tmp, path)
    ms = (time.perf_counter() - t0) * 1000.0
    extra = []
    if tot.get("images"):
        extra.append("%s images left" % tot["images"])
    if tot.get("shading_dicts"):
        extra.append("%s shading dicts in resources" % tot["shading_dicts"])
    summary = "%s; %s streams changed%s" % (
        _fmt(tot), tot.get("streams_changed", 0), ("; " + ", ".join(extra)) if extra else "")
    return {"total": tot, "summary": summary, "ms": ms}




def _page_from_label(label):
    parts = str(label).split()
    if len(parts) >= 2 and parts[0] == "page" and parts[1].isdigit():
        return int(parts[1]) - 1
    return None


def reports_by_page(reports):
    """Sum rewrite stats per 0-based page from flatten_pdf report labels."""
    out = {}
    for label, st, err in reports or []:
        idx = _page_from_label(label)
        if idx is None or not st:
            continue
        slot = out.setdefault(idx, dict(changed=0, cs=0, fill=0, stroke=0,
                                        kept_white=0, pattern_left=0,
                                        shading_left=0, unresolved=0, streams_changed=0))
        for k in ("changed", "cs", "fill", "stroke", "kept_white", "pattern_left",
                  "shading_left", "unresolved"):
            slot[k] += st[k]
        if st["changed"]:
            slot["streams_changed"] += 1
    return out


def inspect_pages(path, keep_white=True, thresh=0.95, type3=True, pages=None):
    """Count color ops that would be rewritten, without changing any file.

    Returns {"pages": {idx: stats}, "total": totals, "ms": ms}.
    """
    import time
    t0 = time.perf_counter()
    pdf = pikepdf.open(path)
    try:
        reports, tot = flatten_pdf(pdf, keep_white=keep_white, thresh=thresh,
                                   type3=type3, pages=pages, dry_run=True)
    finally:
        pdf.close()
    return {"pages": reports_by_page(reports), "total": tot,
            "ms": (time.perf_counter() - t0) * 1000.0}


def _page_content_bytes(page):
    c = page.get("/Contents")
    if c is None:
        return None
    if isinstance(c, pikepdf.Array):
        chunks = []
        for item in c:
            try:
                chunks.append(item.read_bytes())
            except Exception:
                pass
        return b"\n".join(chunks) if chunks else None
    try:
        return c.read_bytes()
    except Exception:
        return None


def _sync_page_contents(doc, pdf, index):
    """Make pymupdf page contents match pikepdf after an array was collapsed."""
    c = pdf.pages[index].get("/Contents")
    if c is None or isinstance(c, pikepdf.Array):
        return
    try:
        og = c.objgen[0]
        data = c.read_bytes()
    except Exception:
        return
    mupage = doc[index]
    xrefs = list(mupage.get_contents() or [])
    if og in xrefs:
        if len(xrefs) != 1:
            mupage.set_contents(og)
        return
    if xrefs:
        doc.update_stream(xrefs[0], data)
        if len(xrefs) != 1:
            mupage.set_contents(xrefs[0])
        return
    xref = doc.get_new_xref()
    doc.update_stream(xref, data)
    mupage.set_contents(xref)


def apply_flatten_to_doc(doc, pages=None, keep_white=True, thresh=0.95, type3=True):
    """Flatten selected pages in an open pymupdf document, in memory.

    Opens a pikepdf view of the same bytes, rewrites color operators, and
    copies the changed streams back by xref so object numbers stay put.
    The file on disk is not written. Returns (reports, totals, patches).
    ``patches`` can be applied later to another pymupdf copy of the same file
    (for example the encoded-image working copy) with apply_patches.
    """
    import io
    raw = doc.tobytes(garbage=0, deflate=False)
    pdf = pikepdf.open(io.BytesIO(raw))
    try:
        reports, tot = flatten_pdf(pdf, keep_white=keep_white, thresh=thresh,
                                   type3=type3, pages=pages, dry_run=False)
        wanted = range(len(pdf.pages)) if pages is None else pages
        patches = []
        for obj in pdf.objects:
            if not isinstance(obj, pikepdf.Stream):
                continue
            try:
                og = obj.objgen[0]
                data = obj.read_bytes()
            except Exception:
                continue
            if og >= doc.xref_length() or not doc.xref_is_stream(og):
                continue
            try:
                old = doc.xref_stream(og)
            except Exception:
                old = None
            if old != data:
                doc.update_stream(og, data)
                patches.append(("stream", og, data))
        for i in wanted:
            before = list(doc[i].get_contents() or [])
            _sync_page_contents(doc, pdf, i)
            after = list(doc[i].get_contents() or [])
            data = _page_content_bytes(pdf.pages[i])
            if data is not None and (before != after or not any(k == "contents" and v == i for k, v, _d in patches)):
                # Record a page-contents patch so a copy of the original file
                # (array /Contents) can be updated the same way.
                if before != after or (after and doc.xref_stream(after[0]) == data):
                    patches.append(("contents", i, data))
    finally:
        pdf.close()
    # Drop duplicate contents patches (last wins)
    seen = {}
    ordered = []
    for item in patches:
        key = (item[0], item[1])
        if key in seen:
            ordered[seen[key]] = item
        else:
            seen[key] = len(ordered)
            ordered.append(item)
    return reports, tot, ordered


def apply_patches(doc, patches):
    """Replay flatten stream patches onto a pymupdf document of the same file."""
    if not patches or doc is None:
        return
    for kind, key, data in patches:
        if kind == "stream":
            try:
                if key < doc.xref_length() and doc.xref_is_stream(key):
                    doc.update_stream(key, data)
            except Exception:
                pass
        elif kind == "contents":
            try:
                page = doc[key]
                xrefs = list(page.get_contents() or [])
                if xrefs:
                    doc.update_stream(xrefs[0], data)
                    if len(xrefs) != 1:
                        page.set_contents(xrefs[0])
                else:
                    xref = doc.get_new_xref()
                    doc.update_stream(xref, data)
                    page.set_contents(xref)
            except Exception:
                pass


def inspect_doc(doc, keep_white=True, thresh=0.95, type3=True, pages=None):
    """Like inspect_pages, but for an already-open pymupdf document."""
    import io, time
    t0 = time.perf_counter()
    pdf = pikepdf.open(io.BytesIO(doc.tobytes(garbage=0, deflate=False)))
    try:
        reports, tot = flatten_pdf(pdf, keep_white=keep_white, thresh=thresh,
                                   type3=type3, pages=pages, dry_run=True)
    finally:
        pdf.close()
    return {"pages": reports_by_page(reports), "total": tot,
            "ms": (time.perf_counter() - t0) * 1000.0}
