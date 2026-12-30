# -*- coding: utf-8 -*-
"""Smallest image encoding whose error stays under a threshold.

The error metric is the mean absolute error (MAE) of decoded samples on a
0-255 scale. A single outlier pixel is not treated as a hard failure: JPEG
and palette encodings always have a few pixels far from the original, so the
tail is the 99.5th percentile of absolute error, not the maximum. A candidate
is acceptable when

    MAE <= threshold  and  p99.5 error <= max(16, threshold * 4).

The default threshold is 4, so the percentile limit is 16. The true maximum
is still recorded as error_max, but it does not mark the row over the limit.

1bpp and JBIG2 of an already-near-binary scan (about 90% of pixels already
ink or paper) are judged on MAE alone. Scanner antialiasing at edges inflates
p99.5 and max even when the mean error is small; MAE already reflects how
much of the page is mid-gray. A color or continuous-tone page still has to
pass both MAE and p99.5, so a bad 1bpp reduction stays over the limit.
Pixels of a
large image are strided down to about 200 000 samples for this search; the
stride is regular, so thin features still contribute to the mean. Candidates
are tried from smallest to largest and the search stops at the first one
that passes. Only that winner is entropy-coded:

  * 1 bpp: CCITT Group 4, or JBIG2 when the jbig2 tool is available and smaller
  * gray and indexed: Flate (zlib)
  * JPEG only when the image is already DCT and the JPEG is smaller than Flate

An image that is already 1-bit CCITT or JBIG2 is kept and not encoded again.
"""
import io
import os
import shutil
import subprocess
import tempfile
import threading
import zlib

# Mean absolute error on a 0-255 scale. See the module docstring.
DEFAULT_ERROR_MAE = 4.0
_SAMPLE_PIXELS = 200000
_ENCODE_PIXELS = 1500000


def _limit(threshold):
    threshold = float(threshold)
    return threshold, max(16.0, threshold * 4.0)


# A scanned page of ink on paper is already almost binary; mid-gray lives
# only on antialiased edges. Thresholding those edges produces a fat error
# tail even when the page looks right as 1bpp.
NEAR_BINARY_TOL = 16
NEAR_BINARY_FRAC = 0.90
BILEVEL_TARGETS = ("1bpp", "jbig2")


def is_near_binary(sample, tol=NEAR_BINARY_TOL, frac=NEAR_BINARY_FRAC):
    """True when almost every pixel is already ink or paper."""
    import numpy as np
    if sample is None:
        return False
    arr = np.asarray(sample)
    if arr.size == 0:
        return False
    if arr.ndim >= 3 and arr.shape[-1] >= 3:
        rgb = arr[..., :3].astype(np.float32)
        y = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    else:
        y = arr.astype(np.float32)
    return float(np.mean((y <= tol) | (y >= 255 - tol))) >= frac


class NearBinaryMemo:
    """is_near_binary for one image, computed at most once per distinct array.

    Holds only the arrays it was asked about (by reference, while the caller
    holds them) and a bool for each, so nothing outlives the image's analysis.
    The full-size samples and the strided view used for estimates are kept
    apart, so every candidate gets exactly the answer it got before.
    """
    def __init__(self):
        self._seen = []

    def __call__(self, sample):
        for arr, value in self._seen:
            if arr is sample:
                return value
        value = is_near_binary(sample)
        self._seen.append((sample, value))
        return value


_NEAR_BINARY = None
_NEAR_LOCK = threading.Lock()
_NEAR_LIMIT = 64


def near_binary_cached(path, xref, arr):
    """is_near_binary of a decoded xref, remembered per (file, xref).

    Only the bool is kept (a few dozen entries), never the pixels.
    """
    import os
    from collections import OrderedDict
    global _NEAR_BINARY
    key = (os.path.abspath(path), int(xref))
    with _NEAR_LOCK:
        if _NEAR_BINARY is None:
            _NEAR_BINARY = OrderedDict()
        if key in _NEAR_BINARY:
            _NEAR_BINARY.move_to_end(key)
            return _NEAR_BINARY[key]
    value = is_near_binary(arr)
    with _NEAR_LOCK:
        _NEAR_BINARY[key] = value
        while len(_NEAR_BINARY) > _NEAR_LIMIT:
            _NEAR_BINARY.popitem(last=False)
    return value


def candidate_is_over(target_id, mae, p995, threshold, sample=None, near_binary=None):
    """Whether a candidate exceeds the documented error limits.

    1bpp/JBIG2 of a near-binary scan is judged on MAE only. Other targets
    also need p99.5 <= max(16, 4 * threshold). Max error is never a gate.
    """
    threshold, max_ok = _limit(threshold if threshold is not None else 4.0)
    tid = str(target_id or "")
    try:
        if mae is not None and float(mae) > float(threshold):
            return True
    except (TypeError, ValueError):
        pass
    if tid in BILEVEL_TARGETS:
        if near_binary is None:
            near_binary = is_near_binary(sample)
        if near_binary:
            return False
    try:
        if p995 is not None and float(p995) > float(max_ok):
            return True
    except (TypeError, ValueError):
        pass
    return False


def document_target_ids():
    """Stable list for the document-wide Analysis target picker."""
    return (
        "recommended", "keep", "jbig2", "1bpp",
        "gray-2", "gray-4", "gray-8",
        "indexed-16", "indexed-32", "indexed-64", "indexed-256",
        "jpeg-45", "jpeg-85",
    )


def document_target_label(target_id):
    tid = str(target_id or "recommended")
    if tid == "recommended":
        return "Recommended (per image)"
    if tid == "keep":
        return "keep original"
    return notation(tid)


def _sample(arr, limit=_SAMPLE_PIXELS):
    n = arr.shape[0] * arr.shape[1]
    if n <= limit:
        return arr, 1
    step = int(round((n / float(limit)) ** 0.5)) or 1
    return arr[::step, ::step], step


def _mae_max(original, quantized):
    """Return (mae, p99.5, true max) of absolute error on a 0-255 scale."""
    import numpy as np
    diff = np.abs(original.astype(np.int16) - quantized.astype(np.int16))
    if diff.size == 0:
        return 0.0, 0.0, 0
    mae = float(diff.mean())
    # One wild pixel must not fail a palette or JPEG. p99.5 is the tail we gate on.
    p995 = float(np.percentile(diff, 99.5))
    return mae, p995, int(diff.max())


def _quantize_gray(y, bpp):
    import numpy as np
    y = y.astype(np.int16)
    if bpp == 1:
        return np.where(y >= 128, 255, 0).astype(np.uint8)
    if bpp >= 8:
        return y.astype(np.uint8)
    levels = (1 << bpp) - 1
    q = np.rint(y.astype(np.float32) * levels / 255.0)
    return np.rint(q * 255.0 / levels).astype(np.uint8)


def _as_gray(sample):
    import numpy as np
    if sample.ndim == 2:
        return sample
    rgb = sample[..., :3].astype(np.float32)
    y = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    return np.clip(y, 0, 255).astype(np.uint8)


def _neutral(sample):
    import numpy as np
    if sample.ndim == 2 or sample.shape[-1] < 3:
        return True
    rgb = sample[..., :3].astype(np.int16)
    chroma = (rgb.max(axis=2) - rgb.min(axis=2)) / 255.0
    return float(np.percentile(chroma, 99)) <= 0.03


def pil_namespace(image, enum_name):
    """Pillow 9.1 put constants on enums. Pillow 8 and 9.0 keep them on Image."""
    return getattr(image, enum_name, image)


def pil_const(image, enum_name, name, default):
    return getattr(pil_namespace(image, enum_name), name, default)


def dither_supported():
    """True when Image.quantize accepts a dither argument.

    Pillow applies that argument only together with palette=. A build that
    has no dither parameter cannot honor an indexed-N-d candidate.
    """
    import inspect
    try:
        from PIL import Image
        return "dither" in inspect.signature(Image.Image.quantize).parameters
    except (TypeError, ValueError, AttributeError):
        return False


def _has_libimagequant():
    try:
        from PIL import features
        return bool(features.check_feature("libimagequant"))
    except Exception:
        return False


def _quantize_colors(im, n, method):
    """Build a palette image. The dither argument is ignored without palette=."""
    try:
        return im.quantize(colors=int(n), method=method, dither=0)
    except TypeError:
        return im.quantize(colors=int(n), method=method)


def _rgb_to_lab(rgb):
    """rgb float array (..., 3) in 0..255 to Lab."""
    import numpy as np
    x = np.clip(rgb.astype(np.float32) / 255.0, 0, 1)
    lin = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)
    m = np.array([
        [0.4124, 0.3576, 0.1805],
        [0.2126, 0.7152, 0.0722],
        [0.0193, 0.1192, 0.9505],
    ], np.float32)
    xyz = lin @ m.T
    xyz = xyz / np.array([0.95047, 1.0, 1.08883], np.float32)
    delta = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16.0 / 116.0)
    lab = np.empty_like(xyz)
    lab[..., 0] = 116.0 * delta[..., 1] - 16.0
    lab[..., 1] = 500.0 * (delta[..., 0] - delta[..., 1])
    lab[..., 2] = 200.0 * (delta[..., 1] - delta[..., 2])
    return lab


def _fit_palette(rgb, n):
    """n RGB colors. Median-cut (or libimagequant), then k-means with extremes pinned.

    The fit uses a downscaled copy. Darkest and lightest pixels stay in the
    palette so thin black text is not spent on JPEG-noise shades of blue.
    """
    import numpy as np
    from PIL import Image
    n = max(2, min(256, int(n)))
    sample = rgb
    if max(rgb.shape[0], rgb.shape[1]) > 240:
        from krop.preview import limit_edge
        sample = limit_edge(np.ascontiguousarray(rgb[..., :3]), 240)
    flat = np.ascontiguousarray(sample[..., :3]).reshape(-1, 3).astype(np.float32)
    if flat.shape[0] > 40000:
        step = int(flat.shape[0] / 40000) + 1
        flat = flat[::step]
    luma = flat @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    dark = flat[int(np.argmin(luma))]
    light = flat[int(np.argmax(luma))]
    im = Image.fromarray(np.ascontiguousarray(sample[..., :3], dtype=np.uint8), "RGB")
    method = pil_const(Image, "Quantize", "MEDIANCUT", 0)
    if _has_libimagequant():
        method = pil_const(Image, "Quantize", "LIBIMAGEQUANT", method)
    try:
        q = _quantize_colors(im, n, method)
        pal = np.array(q.getpalette()[:n * 3], np.float32).reshape(n, 3)
    except Exception:
        octree = pil_const(Image, "Quantize", "FASTOCTREE", 2)
        q = _quantize_colors(im, n, octree)
        pal = np.array(q.getpalette()[:n * 3], np.float32).reshape(n, 3)
    pins = []
    for color in (dark, light):
        dist = ((pal - color) ** 2).sum(axis=1)
        slot = int(np.argmin(dist))
        if slot in pins and n > len(pins):
            order = np.argsort(dist)
            for cand in order[::-1]:
                if int(cand) not in pins:
                    slot = int(cand)
                    break
        pal[slot] = color
        pins.append(slot)
    lab_s = _rgb_to_lab(flat)
    centers = _rgb_to_lab(pal)
    for _ in range(4):
        dist = ((lab_s[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)
        assign = np.argmin(dist, axis=1)
        for i in range(n):
            if i in pins:
                continue
            members = flat[assign == i]
            if len(members):
                pal[i] = members.mean(axis=0)
        centers = _rgb_to_lab(pal)
    return np.clip(np.rint(pal), 0, 255).astype(np.uint8)


def _palette_image(pal):
    from PIL import Image
    image = Image.new("P", (1, 1))
    data = []
    for row in pal:
        data.extend(int(v) for v in row)
    data.extend([0] * (768 - len(data)))
    image.putpalette(data[:768])
    return image


def _map_palette(im, pal, dither):
    """Map an RGB image through pal. Dither uses quantize(palette=, dither=)."""
    import numpy as np
    from PIL import Image
    pal_img = _palette_image(pal)
    none = pil_const(Image, "Dither", "NONE", 0)
    floyd = pil_const(Image, "Dither", "FLOYDSTEINBERG", 3)
    # NONE is 0, which is also NEAREST. It is only passed as the dither argument.
    which = floyd if dither else none
    if dither and not dither_supported():
        raise TypeError("dither is not supported")
    try:
        out = im.quantize(palette=pal_img, dither=which)
    except TypeError:
        if dither:
            raise
        # method must be an int: Pillow looks up Quantize only when it is omitted,
        # and that name does not exist on Pillow 9.0.
        out = im.quantize(palette=pal_img, method=0)
    return np.asarray(out.convert("RGB"))


def _denoise_chroma(rgb):
    """3x3 box blur of chroma only. Luma stays so text edges remain."""
    import numpy as np
    x = rgb.astype(np.float32)
    r, g, b = x[..., 0], x[..., 1], x[..., 2]
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cb = 128.0 - 0.168736 * r - 0.331264 * g + 0.5 * b
    cr = 128.0 + 0.5 * r - 0.418688 * g - 0.081312 * b

    def box(ch):
        p = np.pad(ch, 1, mode="edge")
        return (
            p[:-2, :-2] + p[:-2, 1:-1] + p[:-2, 2:]
            + p[1:-1, :-2] + p[1:-1, 1:-1] + p[1:-1, 2:]
            + p[2:, :-2] + p[2:, 1:-1] + p[2:, 2:]
        ) / 9.0

    cb, cr = box(cb), box(cr)
    cb = cb - 128.0
    cr = cr - 128.0
    r = y + 1.402 * cr
    g = y - 0.344136 * cb - 0.714136 * cr
    b = y + 1.772 * cb
    return np.clip(np.rint(np.stack([r, g, b], axis=-1)), 0, 255).astype(np.uint8)


def _indexed(sample, n, dither=False, smooth=False):
    """Return (reconstructed uint8 array, ok).

    The palette is fit on a downscale, with the darkest and lightest colors
    kept, then the full image is mapped. Dither is Floyd-Steinberg through
    quantize(palette=). smooth blurs chroma before the fit and the map;
    the caller still compares the result with the original.
    """
    try:
        import numpy as np
        from PIL import Image
    except Exception:
        return None, False
    if dither and not dither_supported():
        return None, False
    rgb = sample[..., :3] if getattr(sample, "ndim", 0) == 3 else np.repeat(sample[:, :, None], 3, axis=2)
    rgb = np.ascontiguousarray(rgb, dtype=np.uint8)
    src = _denoise_chroma(rgb) if smooth else rgb
    try:
        pal = _fit_palette(src, n)
        im = Image.fromarray(src, "RGB")
        back = _map_palette(im, pal, dither)
    except Exception:
        return None, False
    return np.ascontiguousarray(back, dtype=np.uint8), True


def _pack_gray(y, bpp):
    import numpy as np
    if bpp >= 8:
        return y.astype(np.uint8).tobytes()
    levels = (1 << bpp) - 1
    idx = np.rint(y.astype(np.float32) * levels / 255.0).astype(np.uint8)
    if bpp == 1:
        return np.packbits(idx, axis=1).tobytes()
    if bpp == 2:
        h, w = idx.shape
        pad = (-w) % 4
        if pad:
            idx = np.pad(idx, ((0, 0), (0, pad)))
        idx = idx.reshape(h, -1, 4)
        byte = (idx[:, :, 0] << 6) | (idx[:, :, 1] << 4) | (idx[:, :, 2] << 2) | idx[:, :, 3]
        return byte.astype(np.uint8).tobytes()
    if bpp == 4:
        h, w = idx.shape
        if w % 2:
            idx = np.pad(idx, ((0, 0), (0, 1)))
        idx = idx.reshape(h, -1, 2)
        byte = (idx[:, :, 0] << 4) | idx[:, :, 1]
        return byte.astype(np.uint8).tobytes()
    return idx.tobytes()


def _flate_size(raw):
    if not raw:
        return 0
    return len(zlib.compress(raw, 9))


def _ccitt_size(bits):
    """Byte size of a Group 4 payload. bits is uint8 0/255."""
    try:
        from PIL import Image
    except Exception:
        return None
    im = Image.fromarray(bits, "L").convert("1")
    buf = io.BytesIO()
    im.save(buf, format="TIFF", compression="group4")
    try:
        t = Image.open(io.BytesIO(buf.getvalue()))
        cnts = t.tag_v2[279]
        if isinstance(cnts, tuple):
            return int(sum(cnts))
        return int(cnts)
    except Exception:
        return len(buf.getvalue())


def _jbig2_size(bits):
    tool = shutil.which("jbig2")
    if not tool:
        return None
    if bits.shape[0] * bits.shape[1] > _ENCODE_PIXELS:
        return None
    try:
        import numpy as np
        packed = np.packbits(bits >= 128, axis=1).tobytes()
        fd, path = tempfile.mkstemp(suffix=".pbm")
        os.close(fd)
        try:
            with open(path, "wb") as fh:
                fh.write(b"P4\n%d %d\n" % (bits.shape[1], bits.shape[0]))
                fh.write(packed)
            proc = subprocess.run([tool, "-p", path], check=False, capture_output=True, timeout=3)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        if proc.returncode != 0 or not proc.stdout:
            return None
        return len(proc.stdout)
    except Exception:
        return None


def _jpeg_size(arr):
    try:
        from PIL import Image
    except Exception:
        return None
    mode = "L" if arr.ndim == 2 else "RGB"
    data = arr if arr.ndim == 2 else arr[..., :3]
    im = Image.fromarray(data, mode)
    buf = io.BytesIO()
    try:
        im.save(buf, format="JPEG", quality=80, optimize=True)
    except Exception:
        return None
    return len(buf.getvalue())


def _error_against(sample, recon):
    """MAE of a gray or RGB reconstruction against the original samples."""
    import numpy as np
    if sample.ndim == 2:
        got = recon if recon.ndim == 2 else recon[..., 0]
        return _mae_max(sample, got)
    src = sample[..., :3]
    if recon.ndim == 2:
        got = np.repeat(recon[:, :, None], 3, axis=2)
    else:
        got = recon[..., :3]
    return _mae_max(src, got)


def _encode_gray(y, bpp, source_filter, full_pixels, sample_pixels, allow_jbig2=True):
    """Return (nbytes, codec) for a gray image of bpp bits."""
    scale = 1.0
    if full_pixels > sample_pixels and sample_pixels:
        scale = float(full_pixels) / float(sample_pixels)
    elif full_pixels > _ENCODE_PIXELS and sample_pixels and sample_pixels < full_pixels:
        scale = float(full_pixels) / float(sample_pixels)
    enc = y
    if bpp == 1:
        bits = _quantize_gray(enc, 1)
        sizes = []
        ccitt = _ccitt_size(bits)
        if ccitt:
            sizes.append((int(ccitt * scale), "CCITT"))
        jbig = _jbig2_size(bits) if allow_jbig2 and scale == 1.0 else None
        if jbig:
            sizes.append((jbig, "JBIG2"))
        if sizes:
            return min(sizes)
        return int(_flate_size(_pack_gray(bits, 1)) * scale), "Flate"
    raw = _pack_gray(_quantize_gray(enc, bpp), bpp)
    flate = int(_flate_size(raw) * scale)
    if source_filter == "DCT" and bpp >= 8:
        jpg = _jpeg_size(_quantize_gray(enc, 8))
        if jpg and int(jpg * scale) < flate:
            return int(jpg * scale), "DCT"
    return flate, "Flate"


def structure_text(channels, bpc, indexed_colors=None):
    """Compact channels-and-bits label, e.g. ``1ch 1bpp`` or ``idx 8bpp (16 colors)``."""
    bpc = int(bpc or 0)
    if indexed_colors:
        return "idx %dbpp (%d colors)" % (bpc, int(indexed_colors))
    channels = int(channels or 1)
    return "%dch %dbpp" % (channels, channels * max(bpc, 0))



def _jbig2_available():
    return shutil.which("jbig2") is not None


def notation(target_id):
    """Channels-and-bits label for a storage target id."""
    tid = str(target_id or "keep")
    if tid in ("1bpp", "gray-1"):
        return "1ch 1bpp"
    if tid == "jbig2":
        return "1ch 1bpp JBIG2"
    if tid == "gray-2":
        return "1ch 2bpp"
    if tid == "gray-4":
        return "1ch 4bpp"
    if tid == "gray-8":
        return "1ch 8bpp"
    if tid == "rgb-24":
        return "3ch 24bpp Flate"
    if tid.startswith("gray-jpeg-"):
        return "1ch 8bpp JPEG q%s" % tid.rsplit("-", 1)[-1]
    if tid.startswith("jpeg-"):
        return "3ch 24bpp JPEG q%s" % tid.split("-", 1)[1]
    if tid.startswith("indexed-"):
        n, dither, smooth = _indexed_flags(tid)
        bits = 1 if n <= 2 else 2 if n <= 4 else 4 if n <= 16 else 8
        label = structure_text(1, bits, n or None)
        if smooth:
            label += " smooth"
        if dither:
            label += " dither"
        return label
    if tid == "keep":
        return "keep"
    return tid


def ladder_ids(kind, bpc, filt):
    """Target ids offered for an image, smallest-looking first, keep last."""
    filt = filt or ""
    if kind in ("bilevel", "undecodable", None):
        ids = ["1bpp", "gray-2", "gray-4", "gray-8"]
        if _jbig2_available():
            ids.append("jbig2")
        ids.append("keep")
        return ids
    ids = []
    already_rgb = kind == "color" and int(bpc or 8) >= 8 and filt in ("Flate", "LZW")
    if not already_rgb:
        ids.append("rgb-24")
    for quality in (95, 85, 75, 60, 45):
        ids.append("jpeg-%d" % quality)
    for colors in (256, 128, 64, 32, 16, 8, 4):
        # Indexed candidates are desky-scan-tools' x17 palette (pdf-to-gray.py
        # --palette), not a separate dithered encoder.
        ids.append("indexed-%d" % colors)
    ids.extend(["gray-8", "gray-4", "gray-2", "gray-jpeg-85", "gray-jpeg-60", "1bpp"])
    if _jbig2_available():
        ids.append("jbig2")
    ids.append("keep")
    return ids


def _rgb(arr):
    import numpy as np
    if arr.ndim == 2:
        return np.repeat(arr[:, :, None], 3, axis=2)
    return np.ascontiguousarray(arr[..., :3], dtype=np.uint8)


def _jpeg_roundtrip(arr, quality):
    """Return (decoded uint8 array, jpeg byte size)."""
    import numpy as np
    from PIL import Image
    mode = "L" if getattr(arr, "ndim", 0) == 2 else "RGB"
    data = np.ascontiguousarray(arr if mode == "L" else arr[..., :3], dtype=np.uint8)
    im = Image.fromarray(data, mode)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=int(quality))
    raw = buf.getvalue()
    back = np.asarray(Image.open(io.BytesIO(raw)).convert(mode))
    return back, len(raw)


def reconstruct(arr, target_id):
    """Pixels a target would show, including a real JPEG round-trip."""
    import numpy as np
    tid = str(target_id or "keep")
    if _desky_target(tid) and not tid.startswith("gray-jpeg-"):
        from krop.pdfimage import decode_stream, encode_stream
        blob = encode_stream(arr, tid, neutral_tol=2)
        if blob and blob.get("recon") is not None:
            return np.ascontiguousarray(blob["recon"], dtype=np.uint8)
        if blob and blob.get("data"):
            return decode_stream(blob)
    if tid in ("keep", "rgb-24"):
        return _rgb(arr)
    if tid in ("1bpp", "jbig2"):
        y = _quantize_gray(_as_gray(arr), 1)
        return np.repeat(y[:, :, None], 3, axis=2)
    if tid in ("gray-2", "gray-4", "gray-8"):
        bpp = int(tid.split("-")[1])
        y = _as_gray(arr)
        if bpp < 8:
            y = _quantize_gray(y, bpp)
        return np.repeat(y[:, :, None], 3, axis=2)
    if tid.startswith("gray-jpeg-"):
        back, _size = _jpeg_roundtrip(_as_gray(arr), int(tid.rsplit("-", 1)[-1]))
        if back.ndim == 3:
            back = back[:, :, 0]
        return np.repeat(back[:, :, None], 3, axis=2)
    if tid.startswith("jpeg-"):
        back, _size = _jpeg_roundtrip(_rgb(arr), int(tid.split("-", 1)[1]))
        return np.ascontiguousarray(back, dtype=np.uint8)
    if tid.startswith("indexed-"):
        n, dither, smooth = _indexed_flags(tid)
        back, ok = _indexed(_rgb(arr), n, dither=dither, smooth=smooth)
        if ok:
            return np.ascontiguousarray(back, dtype=np.uint8)
    return _rgb(arr)


def _indexed_flags(target_id):
    """Return (colors, dither, smooth) for an indexed target id."""
    body = str(target_id)[len("indexed-"):]
    dither = body.endswith("-d")
    if dither:
        body = body[:-2]
    smooth = body.endswith("-s")
    if smooth:
        body = body[:-2]
    try:
        n = int(body)
    except ValueError:
        n = 0
    return n, dither, smooth


def _indexed_est(recon, scale):
    import numpy as np
    flat = np.ascontiguousarray(recon[..., :3]).reshape(-1, 3)
    _colors, inverse = np.unique(flat, axis=0, return_inverse=True)
    raw = inverse.astype(np.uint8).tobytes()
    est = _flate_size(raw) + int(_colors.shape[0]) * 3
    return int(est * scale), "Flate"


def _desky_target(tid):
    from krop.desky import uses_desky
    return uses_desky(tid)


def _eval_desky(viewed, tid, threshold, stored, neutral_tol=0, raw_jpeg=None, near_of=None):
    """Size and error from the desky-scan-tools encoders, gated as documented."""
    from krop.pdfimage import encode_stream
    blob = encode_stream(viewed, tid, max_err=threshold, raw_jpeg=raw_jpeg, neutral_tol=neutral_tol)
    if not blob:
        entry = _entry(tid, None, None, None, True, stored, None, stored)
        entry["gate"] = "p995"
        entry["refused"] = True
        entry["note"] = "refused: encoder left this image unchanged"
        return entry
    mx = blob.get("max_err")
    mae = blob.get("mean_err")
    p995 = blob.get("p995", mx)
    near = (near_of or is_near_binary)(viewed)
    # The encoder may still flag over on max error; Analysis uses the
    # documented MAE + p99.5 rule (MAE only for 1bpp of a near-binary
    # scan). Max is recorded, not used as a hard gate.
    over = candidate_is_over(tid, mae, p995, threshold, near_binary=near)
    entry = _entry(tid, mae, p995, mx, over, len(blob["data"]), blob.get("codec"), stored)
    entry["gate"] = "mae" if (tid in BILEVEL_TARGETS and near) else "p995"
    entry["near_binary"] = near
    entry["desky"] = True
    return entry


def _eval_target(viewed, target_id, filt, full_pixels, stored, threshold, max_ok, near_of=None):
    """Error, estimated size, and codec for one ladder step. None if unavailable."""
    import numpy as np
    tid = str(target_id)
    sample_pixels = max(1, int(viewed.shape[0]) * int(viewed.shape[1]))
    scale = float(full_pixels) / float(sample_pixels) if full_pixels > sample_pixels else 1.0
    if _desky_target(tid):
        return _eval_desky(viewed, tid, threshold, stored, neutral_tol=2 if (filt or "") == "DCT" else 0,
                           near_of=near_of)
    if tid.startswith("jpeg-"):
        quality = int(tid.rsplit("-", 1)[-1])
        src = _as_gray(viewed) if tid.startswith("gray-jpeg-") else _rgb(viewed)
        try:
            back, nbytes = _jpeg_roundtrip(src, quality)
        except Exception:
            return None
        if getattr(back, "ndim", 0) == 2:
            recon = np.repeat(back[:, :, None], 3, axis=2)
        else:
            recon = back
        est, codec = int(nbytes * scale), "DCT"
    elif tid == "jbig2":
        y = _quantize_gray(_as_gray(viewed), 1)
        recon = np.repeat(y[:, :, None], 3, axis=2)
        jbig = _jbig2_size(y) if scale == 1.0 else None
        if not jbig:
            return None
        est, codec = int(jbig), "JBIG2"
    elif tid == "1bpp":
        y = _quantize_gray(_as_gray(viewed), 1)
        recon = np.repeat(y[:, :, None], 3, axis=2)
        est, codec = _encode_gray(y, 1, filt, full_pixels, sample_pixels, allow_jbig2=False)
    elif tid in ("gray-2", "gray-4", "gray-8"):
        bpp = int(tid.split("-")[1])
        y = _as_gray(viewed)
        if bpp < 8:
            y = _quantize_gray(y, bpp)
        recon = np.repeat(np.ascontiguousarray(y)[:, :, None], 3, axis=2)
        est, codec = _encode_gray(y, bpp, filt, full_pixels, sample_pixels, allow_jbig2=False)
    elif tid == "rgb-24":
        recon = _rgb(viewed)
        est = int(_flate_size(np.ascontiguousarray(recon).tobytes()) * scale)
        codec = "Flate"
    elif tid.startswith("indexed-"):
        recon = reconstruct(viewed, tid)
        est, codec = _indexed_est(recon, scale)
    else:
        return None
    mae, p995, mx = _error_against(viewed, recon)
    near = (near_of or is_near_binary)(viewed)
    over = candidate_is_over(tid, mae, p995, threshold, near_binary=near)
    entry = _entry(tid, mae, p995, mx, over, est, codec, stored)
    entry["gate"] = "mae" if (tid in BILEVEL_TARGETS and near) else "p995"
    entry["near_binary"] = near
    return entry


def _entry(target_id, mae, p995, mx, over, est, codec, stored):
    est_i = None if est is None else int(est)
    pct = None
    if est_i is not None and stored:
        pct = round((stored - est_i) * 100.0 / stored, 1)
    elif est_i is not None:
        pct = 0.0
    return {
        "id": target_id,
        "label": notation(target_id),
        "over": bool(over),
        "error_mae": None if mae is None else round(float(mae), 2),
        "error_p995": None if p995 is None else round(float(p995), 2),
        "error_max": None if mx is None else int(mx),
        "est_bytes": est_i,
        "codec": codec,
        "savings_pct": pct,
    }


def _result(target, mae, p995, mx, est, stored, codec, bpp=None):
    stored = int(stored or 0)
    est = int(est or 0)
    pct = 0.0 if stored <= 0 else (stored - est) * 100.0 / stored
    return {
        "target": target,
        "error_mae": round(float(mae), 2),
        "error_p995": round(float(p995), 2),
        "error_max": int(mx),
        "error_metric": "mae",
        "est_bytes": est,
        "rep_bytes": est,
        "codec": codec,
        "savings_pct": round(pct, 1),
        "suggested_bpp": bpp,
    }


def _keep(stored, filt):
    return _result("keep", 0.0, 0.0, 0, stored, stored, filt or "keep", None)


def _finish(chosen, candidates, stored, filt, bpp):
    out = _result(
        chosen["id"], chosen.get("error_mae") or 0, chosen.get("error_p995") or 0,
        chosen.get("error_max") or 0,
        chosen.get("est_bytes") if chosen.get("est_bytes") is not None else stored,
        stored, chosen.get("codec") or filt or "keep", bpp)
    out["recommended_target"] = chosen["id"]
    out["chosen_target"] = chosen["id"]
    out["target_label"] = chosen.get("label") or notation(chosen["id"])
    out["candidates"] = candidates
    return out


def _bpp_of(target_id):
    tid = str(target_id or "")
    if tid in ("1bpp", "jbig2"):
        return 1
    if tid.startswith("gray-") and tid[5:6].isdigit():
        return int(tid.split("-")[1])
    return None


def _is_heavy(target_id):
    tid = str(target_id or "")
    return tid == "rgb-24" or tid.startswith("jpeg-") or tid.startswith("indexed-") or tid.startswith("gray-jpeg-")


def choose_smallest(candidates, stored):
    """Smallest option under the error limit. Pending options are not eligible."""
    eligible = [
        c for c in candidates or []
        if c.get("id") != "keep" and not c.get("over") and not c.get("pending")
        and c.get("est_bytes") is not None and (not stored or c["est_bytes"] < stored)
    ]
    if not eligible:
        for cand in candidates or []:
            if cand.get("id") == "keep":
                return cand
        return None
    return min(eligible, key=lambda c: (c["est_bytes"], c["id"]))


def recommend(sample, kind, bpc, filt, threshold, width, height, stored_bytes, defer_heavy=False):
    """Pick the smallest stored target whose error stays under the threshold.

    Heavy steps (JPEG, palette) can be left pending so the UI thread's
    analysis pass stays quick. ``fill_pending_file`` measures them later.
    Nothing here is written back into the PDF.
    """
    threshold, max_ok = _limit(threshold if threshold is not None else DEFAULT_ERROR_MAE)
    stored = int(stored_bytes or 0)
    filt = filt or ""
    if sample is None or kind in ("undecodable", "bilevel"):
        keep = _entry("keep", 0, 0, 0, False, stored, filt or "keep", stored)
        candidates = []
        for tid in ladder_ids("bilevel" if kind == "bilevel" else kind, bpc, filt):
            if tid == "keep":
                continue
            known = tid in ("1bpp", "jbig2")
            candidates.append(_entry(
                tid, 0 if known else None, 0 if known else None, 0 if known else None,
                False, stored if tid == "1bpp" and filt in ("CCITT", "JBIG2") else None,
                filt if tid == "1bpp" and filt in ("CCITT", "JBIG2") else None, stored))
        candidates.append(keep)
        if kind == "bilevel" and filt in ("CCITT", "JBIG2"):
            return _finish(keep, candidates, stored, filt, 1)
        return _finish(keep, candidates, stored, filt or "keep", 1 if kind == "bilevel" else None)
    viewed, _step = _sample(sample)
    full_pixels = max(1, int(width or sample.shape[1]) * int(height or sample.shape[0]))
    near_of = NearBinaryMemo()
    candidates = []
    for tid in ladder_ids(kind, bpc, filt):
        if tid == "keep":
            continue
        if defer_heavy and _is_heavy(tid):
            pending = _entry(tid, None, None, None, False, None, None, stored)
            pending["pending"] = True
            candidates.append(pending)
            continue
        src = sample if _desky_target(tid) else viewed
        entry = _eval_target(src, tid, filt, full_pixels, stored, threshold, max_ok, near_of=near_of)
        if entry is not None:
            candidates.append(entry)
    keep = _entry("keep", 0, 0, 0, False, stored, filt or "keep", stored)
    candidates.append(keep)
    chosen = choose_smallest(candidates, stored) or keep
    out = _finish(chosen, candidates, stored, filt, _bpp_of(chosen["id"]))
    if defer_heavy and chosen.get("id") in BILEVEL_TARGETS and not chosen.get("over"):
        # 1-bit already passes and is the smallest measured option; the
        # deferred JPEG, palette and RGB options are not queued. They stay
        # listed as unmeasured, and picking one measures just that one.
        skipped = []
        for cand in candidates:
            if cand.get("pending") and _is_heavy(cand.get("id")):
                cand["pending"] = False
                cand["unmeasured"] = True
                cand["skipped"] = True
                skipped.append(cand.get("id"))
        if skipped:
            out["skipped_heavy"] = {
                "winner": chosen.get("id"),
                "winner_bytes": chosen.get("est_bytes"),
                "targets": skipped,
            }
    return out


def fill_pending_file(path, xref, candidates, stored, filt, threshold, width, height):
    """Measure ladder steps that were left pending. Safe off the UI thread."""
    import numpy as np
    import pymupdf
    pending = [c for c in candidates or [] if c.get("pending")]
    if not pending:
        return list(candidates or [])
    doc = pymupdf.open(path)
    try:
        pix = pymupdf.Pixmap(doc, int(xref))
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        if pix.colorspace and pix.colorspace.n == 4:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        n = pix.n
        arr = np.frombuffer(pix.samples, np.uint8)
        arr = arr.reshape(pix.h, pix.stride)[:, :pix.w * n].reshape(pix.h, pix.w, n).copy()
        if n == 1:
            arr = arr[:, :, 0]
    finally:
        doc.close()
    viewed, _step = _sample(arr)
    full_pixels = max(1, int(width or arr.shape[1]) * int(height or arr.shape[0]))
    limit, max_ok = _limit(threshold if threshold is not None else DEFAULT_ERROR_MAE)
    near_of = NearBinaryMemo()
    filled = []
    for cand in candidates:
        if not cand.get("pending"):
            filled.append(dict(cand))
            continue
        src = arr if _desky_target(cand.get("id")) else viewed
        measured = _eval_target(src, cand.get("id"), filt or "", full_pixels, int(stored or 0), limit, max_ok,
                                near_of=near_of)
        if measured is None:
            skipped = dict(cand)
            skipped["pending"] = False
            filled.append(skipped)
        else:
            measured["pending"] = False
            filled.append(measured)
    return filled


_ENCODE_LOCK = None
_ENCODE_WAIT = {}


def _encode_lock():
    global _ENCODE_LOCK
    if _ENCODE_LOCK is None:
        import threading
        _ENCODE_LOCK = threading.Lock()
    return _ENCODE_LOCK


def encode_file_image(path, xref, target_id, stored_bytes, filt):
    """Trial-encode one candidate for xref. Safe to call off the UI thread.

    The size is the encoded stream length, not an estimate. Measure and
    preview share one encode: a second caller waits for the first instead
    of starting again.
    """
    import os
    import threading
    from krop.pdfimage import cached_entry, cached_encoded
    stored = int(stored_bytes or 0)
    target_id = str(target_id)
    if target_id == "keep":
        return _entry("keep", 0, 0, 0, False, stored, filt or "keep", stored)
    key = (os.path.abspath(path), int(xref), target_id)
    while True:
        lock = _encode_lock()
        with lock:
            hit = cached_entry(path, xref, target_id)
            if hit is not None and (hit.get("refused") or
                                    cached_encoded(path, xref, target_id) is not None):
                return hit
            waiter = _ENCODE_WAIT.get(key)
            if waiter is None:
                waiter = threading.Event()
                _ENCODE_WAIT[key] = waiter
                owner = True
            else:
                owner = False
        if not owner:
            waiter.wait()
            continue
        try:
            return _encode_file_image_now(path, xref, target_id, stored, filt)
        finally:
            with lock:
                _ENCODE_WAIT.pop(key, None)
            waiter.set()


def _encode_file_image_now(path, xref, target_id, stored, filt):
    from krop.desky import stages_begin, stages_take
    stages_begin()
    try:
        return _encode_timed(path, xref, target_id, stored, filt)
    finally:
        stages_take()


def _encode_timed(path, xref, target_id, stored, filt):
    import os
    from krop.desky import stage, stages_take
    from krop.pdfimage import encode_stream, remember
    arr = _load_xref_array(path, xref)
    stage("decode")
    raw_jpeg = None
    neutral_tol = 0
    src = cached_source_stream(path, xref)
    if src and "/DCTDecode" in (src.get("filters") or []):
        raw_jpeg = src.get("raw")
        neutral_tol = 2
    threshold, max_ok = _limit(DEFAULT_ERROR_MAE)
    encoded = encode_stream(
        arr, target_id, max_err=threshold, raw_jpeg=raw_jpeg, neutral_tol=neutral_tol,
        flate_level=1)
    if not encoded:
        stages_take()
        entry = _entry(target_id, None, None, None, True, stored, filt or None, stored)
        entry["gate"] = "p995"
        entry["refused"] = True
        entry["note"] = "refused: encoder left this image unchanged"
        return entry
    mae = encoded.get("mean_err", 0.0)
    mx = encoded.get("max_err", 0)
    p995 = encoded.get("p995", mx)
    near = near_binary_cached(path, xref, arr)
    over = candidate_is_over(target_id, mae, p995, threshold, near_binary=near)
    entry = _entry(
        target_id, mae, p995, mx, over, len(encoded["data"]),
        encoded.get("codec") or "", stored)
    entry["gate"] = "mae" if (str(target_id) in BILEVEL_TARGETS and near) else "p995"
    entry["near_binary"] = near
    if src and src.get("sha"):
        encoded["source_sha"] = src["sha"]
    remember(os.path.abspath(path), int(xref), target_id, encoded, entry, stages_take())
    return entry


def cleanup_file_image(path, xref, target_id, stored_bytes, filt, opts, dpi=600):
    """Run Cleanup on a 1-bit encoding of this image, as a separate applied state.

    The plain 1-bit encode cache is left unchanged (so setting a 1-bit target
    stays fast). The cleaned stream is kept by set_applied_cleanup and is what
    the preview and Save use until the target changes. Never writes the source.
    """
    import os
    import numpy as np
    from krop.cleanup import apply_cleanup
    from krop.desky import encode_bilevel_plane
    from krop.pdfimage import cached_encoded, set_applied_cleanup

    target_id = str(target_id)
    entry = encode_file_image(path, xref, target_id, stored_bytes, filt)
    encoded = cached_encoded(path, xref, target_id, applied=False)
    if not encoded:
        return {"cleanup": None, "entry": entry, "error": "no encoding"}
    plane = encoded.get("plane_raw")
    if plane is None:
        from krop.pdfimage import _compact_plane
        _compact_plane(encoded)
        plane = encoded.get("plane_raw") or encoded.get("plane")
    if plane is None:
        return {"cleanup": None, "entry": entry, "error": "no plane"}
    ink = np.asarray(plane, dtype=np.uint8) <= 127
    ink, stats = apply_cleanup(ink, opts, dpi=dpi or 600)
    white = np.ascontiguousarray((~ink).astype(np.uint8) * 255)
    out = encode_bilevel_plane(
        white, prefer_jbig2=(target_id == "jbig2"), thresh=encoded.get("thresh"))
    if out is None:
        return {"cleanup": stats, "entry": entry, "error": "encode failed"}
    out["plane_raw"] = np.ascontiguousarray(plane)
    out["cleanup"] = stats
    if opts is not None:
        out["cleanup_key"] = opts.key()
        out["cleanup_opts"] = opts
    out["source_path"] = os.path.abspath(path)
    out["source_xref"] = int(xref)
    if encoded.get("source_sha"):
        out["source_sha"] = encoded.get("source_sha")
    set_applied_cleanup(path, xref, {
        "target": target_id, "encoded": out, "entry": entry,
        "stats": stats, "opts": opts,
        "key": out.get("cleanup_key") or "off",
    })
    return {"cleanup": stats, "encoded": out, "entry": entry}


from collections import OrderedDict as _OrderedDict

# Decoded sources, least recently used first out, under byte budgets.
_PIXELS = _OrderedDict()
_STREAMS = _OrderedDict()
_SOURCE_LOCK = threading.Lock()
PIXELS_BUDGET = 256 * 1024 * 1024
STREAMS_BUDGET = 128 * 1024 * 1024


def _source_bytes(v):
    if v is None:
        return 0
    n = getattr(v, "nbytes", None)
    if isinstance(n, int):
        return n
    if isinstance(v, dict):
        return sum(_source_bytes(x) for x in v.values())
    if isinstance(v, (bytes, bytearray)):
        return len(v)
    return 64


def _lru_put(cache, key, value, budget):
    with _SOURCE_LOCK:
        cache[key] = value
        cache.move_to_end(key)
        total = sum(_source_bytes(v) for v in cache.values())
        while total > budget and len(cache) > 1:
            _k, old = cache.popitem(last=False)
            total -= _source_bytes(old)


def _lru_get(cache, key):
    with _SOURCE_LOCK:
        if key not in cache:
            return False, None
        cache.move_to_end(key)
        return True, cache[key]


def clear_source_caches():
    with _SOURCE_LOCK:
        _PIXELS.clear()
        _STREAMS.clear()
    with _NEAR_LOCK:
        if _NEAR_BINARY is not None:
            _NEAR_BINARY.clear()


def _load_xref_array(path, xref):
    """Decoded samples for this xref. Kept so the next target does not decode the JPEG again."""
    import os
    import numpy as np
    import pymupdf
    key = (os.path.abspath(path), int(xref))
    found, hit = _lru_get(_PIXELS, key)
    if found and hit is not None:
        return hit
    doc = pymupdf.open(path)
    try:
        pix = pymupdf.Pixmap(doc, int(xref))
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        if pix.colorspace and pix.colorspace.n == 4:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        n = pix.n
        arr = np.frombuffer(pix.samples, np.uint8)
        arr = np.array(arr.reshape(pix.h, pix.stride)[:, :pix.w * n].reshape(pix.h, pix.w, n), dtype=np.uint8, copy=True)
        if n == 1:
            arr = arr[:, :, 0]
        _lru_put(_PIXELS, key, arr, PIXELS_BUDGET)
        return arr
    finally:
        doc.close()


def cached_source_stream(path, xref):
    """Raw image stream, decoded once per xref. None if it cannot be read."""
    import os
    key = (os.path.abspath(path), int(xref))
    found, hit = _lru_get(_STREAMS, key)
    if found:
        return hit
    try:
        from krop.desky import source_stream
        src = source_stream(path, xref)
    except Exception:
        src = None
    _lru_put(_STREAMS, key, src, STREAMS_BUDGET)
    return src
