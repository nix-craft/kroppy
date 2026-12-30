# -*- coding: iso-8859-1 -*-

"""
Viewer for krop used to display PDF files.

Copyright (C) 2010-2025 Armin Straub, http://arminstraub.com
"""

"""
This program is free software; you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation; either version 3 of the License, or
(at your option) any later version.
"""

import sys
import time

from krop.config import PYQT6
from krop.qt import *

from krop.viewerselections import ViewerSelections
from krop.imagehighlight import (
    HIGHLIGHT_DIM, HIGHLIGHT_HALO, HIGHLIGHT_HALO_WIDTH, HIGHLIGHT_RED,
    HIGHLIGHT_WIDTH, VIEW_DPI, map_image_rects)


def _log_preview_event(viewer, applied, xref, target, t0):
    try:
        from krop.activitylog import log_preview
        ms = (time.perf_counter() - t0) * 1000.0
        page = int(getattr(viewer, "currentPageIndex", 0) or 0) + 1
        if applied:
            log_preview("install", page, xref, target, ms)
            log_preview("draw", page, xref, target, ms)
        else:
            log_preview("skip", page, xref, target, ms,
                        getattr(viewer, "_preview_refusal", None) or "not drawn")
    except Exception:
        pass



class _Spinner(QObject):
    """Repaint the busy glyph. QPainter only, so it works over X11 without GL."""

    def __init__(self, item):
        QObject.__init__(self)
        self._item = item
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self):
        item = self._item
        if item is None or not item.isVisible():
            return
        item._angle = (getattr(item, "_angle", 0) + 30) % 360
        item.update()

    def stop(self):
        self._timer.stop()
        self._item = None


class BusyOverlayItem(QGraphicsItem):
    """Darkens one image and shows a spinner while its preview is computed."""

    def __init__(self, parent):
        QGraphicsItem.__init__(self, parent)
        self._rects = []
        self._angle = 0
        self.setZValue(1200)
        self.setAcceptHoverEvents(True)
        try:
            self.setCursor(Qt.CursorShape.WaitCursor)
        except AttributeError:
            self.setCursor(Qt.WaitCursor)
        try:
            self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        except AttributeError:
            self.setAcceptedMouseButtons(Qt.NoButton)
        self.hide()

    def set_rects(self, rects):
        self.prepareGeometryChange()
        self._rects = list(rects or [])
        self.setVisible(bool(self._rects))
        self.update()

    def rects(self):
        return list(self._rects)

    def boundingRect(self):
        if not self._rects:
            return QRectF()
        x0 = min(r[0] for r in self._rects)
        y0 = min(r[1] for r in self._rects)
        x1 = max(r[0] + r[2] for r in self._rects)
        y1 = max(r[1] + r[3] for r in self._rects)
        return QRectF(x0, y0, x1 - x0, y1 - y0).adjusted(-16, -16, 16, 16)

    def shape(self):
        path = QPainterPath()
        for rect in self._rects:
            path.addRect(QRectF(rect[0], rect[1], rect[2], rect[3]))
        return path

    def hoverEnterEvent(self, event):
        cursor = Qt.CursorShape.WaitCursor if hasattr(Qt, "CursorShape") else Qt.WaitCursor
        scene = self.scene()
        if scene is not None:
            for view in scene.views():
                view.setCursor(cursor)
        QGraphicsItem.hoverEnterEvent(self, event)

    def hoverLeaveEvent(self, event):
        scene = self.scene()
        if scene is not None:
            for view in scene.views():
                view.unsetCursor()
        QGraphicsItem.hoverLeaveEvent(self, event)

    def paint(self, painter, option, widget):
        if not self._rects:
            return
        try:
            no_pen = Qt.PenStyle.NoPen
        except AttributeError:
            no_pen = Qt.NoPen
        painter.setPen(QPen(no_pen))
        painter.setBrush(QBrush(QColor(0, 0, 0, 120)))
        primary = self._rects[0]
        for rect in self._rects:
            if len(rect) > 4 and rect[4]:
                primary = rect
            painter.drawRect(QRectF(rect[0], rect[1], rect[2], rect[3]))
        cx = primary[0] + primary[2] / 2.0
        cy = primary[1] + primary[3] / 2.0
        painter.save()
        center = painter.worldTransform().map(QPointF(cx, cy))
        painter.setWorldTransform(QTransform())
        painter.translate(center)
        painter.rotate(getattr(self, "_angle", 0))
        # Hourglass, drawn in device pixels so the stroke cannot vanish on X11.
        glass = QPainterPath()
        glass.moveTo(-7, -9)
        glass.lineTo(7, -9)
        glass.lineTo(0, 0)
        glass.lineTo(7, 9)
        glass.lineTo(-7, 9)
        glass.lineTo(0, 0)
        glass.closeSubpath()
        painter.fillPath(glass, QBrush(QColor(255, 255, 255)))
        for step in range(8):
            alpha = 50 + step * 25
            painter.fillRect(QRectF(9, -1.5, 5, 3), QColor(255, 255, 255, min(alpha, 255)))
            painter.rotate(45)
        painter.restore()


class _PreviewJob(QThread):
    """Quantize one image off the UI thread. Display only."""
    ready = pyqtSignal(object)

    def __init__(self, path, xref, target, rotation, gen):
        QThread.__init__(self)
        self.path = path
        self.xref = xref
        self.target = target
        self.rotation = rotation
        self.gen = gen

    def run(self):
        rgba = None
        try:
            from krop.preview import preview_rgba
            rgba = preview_rgba(self.path, self.xref, self.target, self.rotation)
        except Exception:
            rgba = None
        self.ready.emit({
            "xref": int(self.xref), "target": self.target,
            "rotation": int(self.rotation or 0), "gen": self.gen, "rgba": rgba,
        })


def _rgba_qimage(rgba):
    import numpy as np
    rgba = np.ascontiguousarray(rgba, dtype=np.uint8)
    height, width, channels = rgba.shape
    try:
        fmt = QImage.Format.Format_RGBA8888 if channels == 4 else QImage.Format.Format_RGB888
    except AttributeError:
        fmt = QImage.Format_RGBA8888 if channels == 4 else QImage.Format_RGB888
    image = QImage(rgba.data, width, height, width * channels, fmt)
    return image.copy()


def _no_mouse(item):
    try:
        item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
    except AttributeError:
        item.setAcceptedMouseButtons(Qt.NoButton)
    try:
        selectable = QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
        focusable = QGraphicsItem.GraphicsItemFlag.ItemIsFocusable
    except AttributeError:
        selectable = QGraphicsItem.ItemIsSelectable
        focusable = QGraphicsItem.ItemIsFocusable
    item.setFlag(selectable, False)
    item.setFlag(focusable, False)


def _fill_frame(painter, rect, width, color, dashed=False):
    """Draw a width-px frame in the painter's current coordinates."""
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    t = float(width)
    edges = (
        QRectF(x - t / 2.0, y - t / 2.0, w + t, t),
        QRectF(x - t / 2.0, y + h - t / 2.0, w + t, t),
        QRectF(x - t / 2.0, y + t / 2.0, t, max(0.0, h - t)),
        QRectF(x + w - t / 2.0, y + t / 2.0, t, max(0.0, h - t)),
    )
    if not dashed:
        for edge in edges:
            painter.fillRect(edge, color)
        return
    # Dashed along the long axis of each edge, in device pixels.
    step = 8.0
    gap = 6.0
    for edge in edges:
        horizontal = edge.width() >= edge.height()
        span = edge.width() if horizontal else edge.height()
        pos = 0.0
        while pos < span:
            take = min(step, span - pos)
            if horizontal:
                painter.fillRect(QRectF(edge.x() + pos, edge.y(), take, edge.height()), color)
            else:
                painter.fillRect(QRectF(edge.x(), edge.y() + pos, edge.width(), take), color)
            pos += step + gap


class ImageOutlineItem(QGraphicsItem):
    """Red frame in the same coordinates as the dim cutout.

    The stroke is filled in device pixels (at least 3 px, plus a white halo)
    so a scaled graphics view cannot shrink it to nothing. That happened with
    a cosmetic QPen over X11.
    """

    def __init__(self, parent, rect):
        QGraphicsItem.__init__(self, parent)
        self._rect = (float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3]))
        self._primary = len(rect) > 4 and bool(rect[4])
        self.setZValue(1000)
        _no_mouse(self)

    def placementRect(self):
        return self._rect

    def isPrimary(self):
        return self._primary

    def boundingRect(self):
        parent = self.parentItem()
        page = getattr(parent, "irect", None) if parent is not None else None
        if page is not None and not page.isNull():
            return QRectF(page).adjusted(-8, -8, 8, 8)
        x, y, w, h = self._rect
        return QRectF(x, y, w, h).adjusted(-8, -8, 8, 8)

    def paint(self, painter, option, widget):
        x, y, w, h = self._rect
        local = QRectF(x, y, w, h)
        painter.save()
        device = painter.worldTransform().mapRect(local)
        painter.setWorldTransform(QTransform())
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        except AttributeError:
            painter.setRenderHint(QPainter.Antialiasing, False)
        _fill_frame(painter, device, HIGHLIGHT_HALO_WIDTH, QColor(*HIGHLIGHT_HALO), dashed=not self._primary)
        _fill_frame(painter, device, HIGHLIGHT_WIDTH, QColor(*HIGHLIGHT_RED), dashed=not self._primary)
        painter.restore()


class ImageHighlightItem(QGraphicsItem):
    """Neutral dim around an image. The red frame is a separate item."""

    def __init__(self, parent):
        QGraphicsItem.__init__(self, parent)
        self._rects = []
        self.setZValue(10)
        _no_mouse(self)
        self._page_rect = QRectF()
        self.hide()

    def set_rects(self, rects):
        self.prepareGeometryChange()
        self._rects = list(rects or [])
        parent = self.parentItem()
        if parent is not None and hasattr(parent, "irect"):
            self._page_rect = QRectF(parent.irect)
        else:
            self._page_rect = QRectF()
        self.setVisible(bool(self._rects))
        self.update()

    def rects(self):
        return list(self._rects)

    def boundingRect(self):
        if not self._rects:
            return QRectF()
        if not self._page_rect.isNull():
            return QRectF(self._page_rect).adjusted(-2, -2, 2, 2)
        x0 = min(r[0] for r in self._rects)
        y0 = min(r[1] for r in self._rects)
        x1 = max(r[0] + r[2] for r in self._rects)
        y1 = max(r[1] + r[3] for r in self._rects)
        return QRectF(x0, y0, x1 - x0, y1 - y0).adjusted(-3, -3, 3, 3)

    def paint(self, painter, option, widget):
        if not self._rects:
            return
        try:
            no_pen = Qt.PenStyle.NoPen
            no_brush = Qt.BrushStyle.NoBrush
            odd = Qt.FillRule.OddEvenFill
            no_aa = QPainter.RenderHint.Antialiasing
        except AttributeError:
            no_pen = Qt.NoPen
            no_brush = Qt.NoBrush
            odd = Qt.OddEvenFill
            no_aa = QPainter.Antialiasing
        page = self._page_rect
        if not page.isNull():
            path = QPainterPath()
            path.setFillRule(odd)
            path.addRect(page)
            for rect in self._rects:
                path.addRect(QRectF(rect[0], rect[1], rect[2], rect[3]))
            painter.setPen(QPen(no_pen))
            painter.setBrush(QBrush(QColor(*HIGHLIGHT_DIM)))
            painter.drawPath(path)


class AbstractViewerItem(QGraphicsItem):
    """Abstract class for displaying a PDF document and for allowing the user
    to create selections."""
    def __init__(self, mainwindow):
        QGraphicsItem.__init__(self)
        self.selections = ViewerSelections(self)
        self._highlight = None
        self._highlight_xref = None
        self.reset()
        self.mainwindow = mainwindow
        self._highlight = ImageHighlightItem(self)
        self._busy = BusyOverlayItem(self)
        self._busy_token = None
        self._busy_xref = None
        self._spinner = _Spinner(self._busy)

    def reset(self):
        self._currentPageIndex = 0
        self.brect = QRectF()
        self.irect = QRectF()
        self._images = []
        self._highlight_xref = None
        if getattr(self, "_highlight", None) is not None:
            self._highlight.set_rects([])
        self._set_outlines([])
        self._text_matches = {}
        self._clear_text_match_items()
        if getattr(self, "_busy", None) is not None:
            self._busy.set_rects([])
        self._busy_token = None
        self._busy_xref = None
        self._preview_tokens = {}
        self.selections.deleteSelections()
        self._preview_cache = {}
        self._preview_wanted = set()
        self._preview_pending = set()
        self._preview_jobs = []
        self._preview_gen = getattr(self, "_preview_gen", 0) + 1
        self._preview_doc = None
        self._preview_plan = []
        self._preview_path = None
        self._ready_streams = {}
        self._preview_choices = ()
        self._working = None
        self._preview_zoom = 1.0
        self._toblack_patches = []
        self._toblack_patched = {}
        self._text_redact_ops = []
        self._text_redacted = {}

    def boundingRect(self):
        return self.brect

    def isPortrait(self):
        return self.irect.width() <= self.irect.height()

    def paint(self, painter, option, widget):
        img = self.getImage(self.currentPageIndex)
        if img is None:
            return
        painter.drawRect(self.irect.adjusted(-1,-1,1,1))
        painter.drawImage(self.irect, img)
        self._paint_previews(painter)

    def mapRectToImage(self, r):
        return r.translated(-self.irect.left(), -self.irect.top())

    def mapRectFromImage(self, r):
        return r.translated(self.irect.left(), self.irect.top())

    def getCurrentPageIndex(self):
        return self._currentPageIndex

    def setCurrentPageIndex(self, idx):
        if idx >= self.numPages():
            idx = self.numPages()-1
        if idx < 0:
            idx = 0
        self._currentPageIndex = idx
        panel = getattr(self.mainwindow, "analysisPanel", None)
        if panel is not None and not getattr(self, "_suspend_analysis_follow", False):
            panel.follow_page(idx + 1)

        img = self.getImage(idx)
        if img is None:
            return
        self.selections.updateSelectionVisibility()

        self.prepareGeometryChange()
        rect = QRectF(img.rect())
        # inflate slightly so that bounding rect will be visible
        padding = 5
        self.brect = QRectF(0,0,rect.width()+2*padding,rect.height()+2*padding)
        self.irect = QRectF(padding,padding,rect.width(),rect.height())
        self.scene().setSceneRect(self.brect)
        self.refreshImageHighlight()
        self.refreshTextMatches()
        mw = getattr(self, "mainwindow", None)
        fn = getattr(mw, "_on_viewer_page_changed", None)
        if fn is not None:
            fn()

    def showImageHighlight(self, xref):
        """Shade every placement of xref on the current page."""
        try:
            self._highlight_xref = int(xref) if xref else None
        except (TypeError, ValueError):
            self._highlight_xref = None
        self.refreshImageHighlight()

    def clearImageHighlight(self):
        self._highlight_xref = None
        if getattr(self, "_highlight", None) is not None:
            self._highlight.set_rects([])
        self._set_outlines([])

    def refreshImageHighlight(self):
        if getattr(self, "_highlight", None) is None:
            return
        xref = self._highlight_xref
        if not xref:
            self._highlight.set_rects([])
            self._set_outlines([])
            return
        rects = self.imagePlacementRects(xref)
        if not rects:
            self._highlight_xref = None
            self._highlight.set_rects([])
            self._set_outlines([])
            return
        self._highlight.set_rects(rects)
        self._set_outlines(rects)
        if getattr(self, "_busy_xref", None):
            busy = self.imagePlacementRects(self._busy_xref)
            if busy and getattr(self, "_busy", None) is not None:
                self._busy.set_rects(busy)

    def _set_outlines(self, rects):
        for item in list(getattr(self, "_outlines", []) or []):
            scene = item.scene()
            if scene is not None:
                scene.removeItem(item)
        self._outlines = []
        for rect in rects or []:
            self._outlines.append(ImageOutlineItem(self, rect))

    def outlineItems(self):
        return [item for item in getattr(self, "_outlines", []) or [] if item.scene() is not None]

    def _clear_text_match_items(self):
        for item in list(getattr(self, "_text_items", []) or []):
            scene = item.scene()
            if scene is not None:
                scene.removeItem(item)
        self._text_items = []

    def setTextMatches(self, pages):
        """Outline regex matches in red. pages is {page_index: [(x0,y0,x1,y1)]}.

        Overlay only: these items are never part of a saved file.
        """
        self._text_matches = {int(k): list(v) for k, v in (pages or {}).items()}
        self.refreshTextMatches()

    def clearTextMatches(self):
        self._text_matches = {}
        self._clear_text_match_items()

    def textMatchCount(self):
        return sum(len(v) for v in (getattr(self, "_text_matches", None) or {}).values())

    def textMatchItems(self):
        return [item for item in getattr(self, "_text_items", []) or [] if item.scene() is not None]

    def refreshTextMatches(self):
        self._clear_text_match_items()
        matches = getattr(self, "_text_matches", None) or {}
        rects = matches.get(int(self.currentPageIndex)) or []
        if not rects:
            return
        doc = getattr(self, "_pdfdoc", None)
        page = None
        if doc is not None and hasattr(doc, "__getitem__"):
            try:
                page = doc[self.currentPageIndex]
            except Exception:
                page = None
        if page is None:
            return
        crop = getattr(page, "cropbox", None) or page.rect
        mapped = map_image_rects(
            rects, getattr(page, "rotation", 0) or 0,
            float(crop.width), float(crop.height), VIEW_DPI,
            (self.irect.left(), self.irect.top()))
        # Every match is drawn as a solid red frame (primary).
        self._text_items = [
            ImageOutlineItem(self, (r[0], r[1], r[2], r[3], True)) for r in mapped]

    def clearPreviews(self):
        """Show the original page again. Encoded streams stay cached."""
        self._preview_wanted = set()
        self._preview_doc = None
        self._preview_choices = ()
        self._preview_shown_logged = set()
        if self._images:
            self._images = [None for _ in self._images]
        self.clearBusy()
        self.update()

    def preview_cache_key(self):
        """(page, zoom, choices) of the working-copy render, or None."""
        if self._preview_doc is None:
            return None
        return (int(self.currentPageIndex), float(self._preview_zoom), tuple(self._preview_choices))

    def _zoom_bucket(self):
        zoom = 1.0
        scene = self.scene() if hasattr(self, "scene") else None
        if scene is not None:
            for view in scene.views():
                try:
                    zoom = max(zoom, abs(float(view.transform().m11())))
                except Exception:
                    continue
        return round(zoom, 2)


    def _log_preview_already_shown(self, page, items):
        """One info line per (page, xref, target); repeats only at verbose."""
        try:
            from krop.activitylog import log_preview, is_verbose
        except Exception:
            return
        shown = getattr(self, "_preview_shown_logged", None)
        if shown is None:
            shown = set()
            self._preview_shown_logged = shown
        verbose = False
        try:
            verbose = bool(is_verbose())
        except Exception:
            pass
        for item in items or []:
            key = (int(page), int(item["xref"]), str(item["target"]))
            if key in shown and not verbose:
                continue
            first = key not in shown
            shown.add(key)
            if first or verbose:
                log_preview("already shown", page, item["xref"], item["target"], 0,
                            None if not verbose or first else "still displayed")

    def setPreviewPlan(self, path, plan, rotation):
        """Remember which images should be drawn from the working copy.

        Streams that are already encoded are installed immediately. The page
        pixmap then comes from MuPDF, at the viewer's usual resolution, scaled
        by the view to the current zoom.
        """
        rot = int(rotation or 0)
        wanted = set()
        items = []
        for item in plan or []:
            try:
                xref = int(item["xref"])
                target = str(item["target"])
            except (TypeError, ValueError, KeyError):
                continue
            if not target or target == "keep":
                continue
            wanted.add((xref, target, rot))
            items.append({"xref": xref, "target": target})
        page = int(getattr(self, "currentPageIndex", 0) or 0) + 1
        cache = getattr(self, "_preview_cache", None) or {}
        already = (
            bool(items)
            and path == getattr(self, "_preview_path", None)
            and wanted == getattr(self, "_preview_wanted", None)
            and getattr(self, "_preview_doc", None) is not None
            and all(key in cache for key in wanted)
        )
        if already:
            self._log_preview_already_shown(page, items)
            return
        self._preview_path = path
        self._preview_plan = items
        self._preview_wanted = wanted
        t0 = time.perf_counter()
        self._hydrate_ready_streams(path, items)
        ready = getattr(self, "_ready_streams", {}) or {}
        applied = False
        if not items:
            self._preview_doc = None
            self._preview_choices = ()
            if self._images:
                self._images = [None for _ in self._images]
        elif self._apply_ready_streams():
            applied = True
            for xref, target, rot in wanted:
                self._preview_cache[(xref, target, rot)] = True
            shown = getattr(self, "_preview_shown_logged", None)
            if shown:
                for item in items:
                    shown.discard((page, int(item["xref"]), str(item["target"])))
        ms = (time.perf_counter() - t0) * 1000.0
        try:
            from krop.activitylog import log_preview
            if not items:
                log_preview("skip", page=page, ms=ms, reason="keep or no preview plan")
            else:
                for item in items:
                    xref, target = int(item["xref"]), str(item["target"])
                    blob = ready.get((xref, target))
                    if blob and blob.get("data"):
                        log_preview("cache hit", page, xref, target, ms, "reused (no re-encode)")
                    if applied:
                        log_preview("install", page, xref, target, ms)
                        log_preview("draw", page, xref, target, ms)
                    elif blob and blob.get("data"):
                        log_preview("skip", page, xref, target, ms, "apply failed")
                    else:
                        log_preview("skip", page, xref, target, ms, "stream not ready")
        except Exception:
            pass
        self.update()

    def _hydrate_ready_streams(self, path, items):
        """Reuse already-encoded streams for this plan. No re-encode."""
        if not path or not items:
            return
        if not hasattr(self, "_ready_streams"):
            self._ready_streams = {}
        ready = self._ready_streams
        try:
            from krop.pdfimage import cached_encoded
        except Exception:
            cached_encoded = None
        for item in items:
            try:
                key = (int(item["xref"]), str(item["target"]))
            except (TypeError, ValueError, KeyError):
                continue
            if ready.get(key) and ready[key].get("data"):
                continue
            enc = None
            if cached_encoded is not None:
                try:
                    enc = cached_encoded(path, key[0], key[1])
                except Exception:
                    enc = None
            if enc and enc.get("data"):
                ready[key] = enc

    def _same_preview_pick(self, xref, target):
        """True if the current page plan still wants this target for xref."""
        plan = getattr(self, "_preview_plan", None) or []
        target = str(target)
        for item in plan:
            try:
                if int(item.get("xref") or 0) == int(xref) and str(item.get("target")) == target:
                    return True
            except (TypeError, ValueError):
                continue
        return False

    def install_preview(self, path, xref, target, encoded, token, rotation=0, rendered=None):
        """Store one encoded image and redraw the page from the working copy.

        ``rendered`` is the page the worker already drew, so the UI thread
        does not decode the image a second time. A stale token is not a new
        pick: if the plan still wants this target, the stream is installed.
        """
        t0 = time.perf_counter()
        try:
            xref = int(xref)
        except (TypeError, ValueError):
            return False
        if not hasattr(self, "_ready_streams"):
            self._ready_streams = {}
        if encoded and encoded.get("data"):
            self._ready_streams[(xref, str(target))] = encoded
        self._preview_path = path or self._preview_path
        self._preview_refusal = None
        expected = (getattr(self, "_preview_tokens", None) or {}).get(xref)
        same_pick = self._same_preview_pick(xref, target)
        if expected is not None and token != expected and not same_pick:
            # The chosen target for this image actually changed.
            self._preview_refusal = "superseded"
            _log_preview_event(self, False, xref, target, t0)
            return False
        if not same_pick:
            # The page changed after the job started. Stream is kept for later.
            self._preview_refusal = "not-on-page"
            _log_preview_event(self, False, xref, target, t0)
            return False
        applied = self._apply_ready_streams()
        if rendered and rendered.get("rgb") is not None:
            self._store_rendered_page(rendered)
        if not applied:
            self._preview_refusal = "not-applied"
        if applied:
            self._preview_cache[(xref, str(target), int(rotation or 0))] = True
            # Same pick: drop the hourglass even if the token is stale.
            if self._busy_xref == xref:
                self.clearBusy()
        _log_preview_event(self, applied, xref, target, t0)
        self.update()
        return applied

    def _store_rendered_page(self, rendered):
        """Keep the worker's page image so the next paint does not call MuPDF."""
        rgb = rendered.get("rgb")
        if rgb is None or not hasattr(rgb, "shape"):
            return
        try:
            page = int(rendered.get("page") or 0)
        except (TypeError, ValueError):
            page = 0
        if page != int(self.currentPageIndex or 0):
            return
        if not self._images or page < 0 or page >= len(self._images):
            return
        self._images[page] = _rgba_qimage(rgb)

    def _apply_ready_streams(self):
        plan = getattr(self, "_preview_plan", None) or []
        path = getattr(self, "_preview_path", None)
        if not plan or not path:
            return False
        choices = {}
        blobs = {}
        ready = getattr(self, "_ready_streams", {}) or {}
        for item in plan:
            key = (int(item["xref"]), str(item["target"]))
            blob = ready.get(key)
            if blob is None:
                continue
            choices[key[0]] = key[1]
            blobs[key] = blob
        if not choices:
            return False
        from krop.pdfimage import live_copy
        working = live_copy(path)
        self._working = working
        working.rebuild(choices, blobs)
        self._ensure_text_redactions(working.doc)
        self._ensure_toblack_patches(working.doc)
        self._preview_doc = working.doc
        self._preview_choices = tuple(sorted(choices.items()))
        self._preview_zoom = self._zoom_bucket()
        if self._images:
            self._images = [None for _ in self._images]
        return True

    def missingPreviews(self):
        wanted = getattr(self, "_preview_wanted", None) or set()
        cache = getattr(self, "_preview_cache", None) or {}
        return [key for key in wanted if key not in cache]

    def showBusy(self, xref, token, rects=None):
        """Darken xref until a preview with this token arrives."""
        try:
            self._busy_xref = int(xref) if xref else None
        except (TypeError, ValueError):
            self._busy_xref = None
        self._busy_token = token
        if self._busy_xref is not None:
            if not hasattr(self, "_preview_tokens"):
                self._preview_tokens = {}
            self._preview_tokens[self._busy_xref] = token
        if rects is None and self._busy_xref:
            rects = self.imagePlacementRects(self._busy_xref)
        if getattr(self, "_busy", None) is not None:
            self._busy.set_rects(rects or [])
        self.update()

    def clearBusy(self):
        self._busy_token = None
        self._busy_xref = None
        if getattr(self, "_busy", None) is not None:
            self._busy.set_rects([])
        self.update()

    def busyVisible(self):
        item = getattr(self, "_busy", None)
        return bool(item is not None and item.isVisible())

    def busyItem(self):
        return getattr(self, "_busy", None)

    def busyRects(self):
        item = getattr(self, "_busy", None)
        if item is None:
            return []
        return item.rects()

    def deliverPreview(self, payload):
        """Store a preview. A token that is no longer current is ignored.

        A non-array payload is refused. The caller clears the busy overlay.
        """
        if not payload or payload.get("rgba") is None:
            return False
        try:
            xref = int(payload.get("xref"))
        except (TypeError, ValueError):
            return False
        token = payload.get("token")
        expected = (getattr(self, "_preview_tokens", None) or {}).get(xref)
        if expected is not None and token != expected:
            return False
        rgba = payload.get("rgba")
        if not hasattr(rgba, "shape"):
            return False
        try:
            image = _rgba_qimage(rgba)
        except Exception:
            return False
        key = (xref, str(payload.get("target")), int(payload.get("rotation") or 0))
        self._preview_cache[key] = image
        self._preview_pending.discard(key)
        if self._busy_token is not None and token == self._busy_token and xref == self._busy_xref:
            self.clearBusy()
        self.update()
        return True

    def previewReady(self):
        return [key for key in self._preview_wanted if key in self._preview_cache]

    def hasPreview(self, xref, target, rotation=0):
        key = (int(xref), str(target))
        if key in dict(getattr(self, "_preview_choices", ()) or ()):
            return True
        return (key[0], key[1], int(rotation or 0)) in (getattr(self, "_preview_cache", None) or {})

    def previewImage(self, xref, target, rotation):
        image = (getattr(self, "_preview_cache", None) or {}).get(
            (int(xref), str(target), int(rotation or 0)))
        if not isinstance(image, QImage):
            return None
        return image

    def _paint_previews(self, painter):
        wanted = getattr(self, "_preview_wanted", None)
        cache = getattr(self, "_preview_cache", None)
        if not wanted or not cache:
            return
        painter.save()
        try:
            hint = QPainter.RenderHint.SmoothPixmapTransform
        except AttributeError:
            hint = QPainter.SmoothPixmapTransform
        painter.setRenderHint(hint, True)
        for key in list(wanted):
            image = cache.get(key)
            if not isinstance(image, QImage):
                continue
            xref = key[0]
            for rect in self.imagePlacementRects(xref):
                painter.drawImage(QRectF(rect[0], rect[1], rect[2], rect[3]), image)
        painter.restore()

    def imageHighlightRects(self):
        if getattr(self, "_highlight", None) is None:
            return []
        return self._highlight.rects()

    def imagePlacementRects(self, xref):
        """Viewer rectangles for xref, or [] when it is not on this page."""
        page = None
        doc = getattr(self, "_pdfdoc", None)
        if doc is not None and hasattr(doc, "__getitem__"):
            try:
                page = doc[self.currentPageIndex]
            except Exception:
                page = None
        if page is None or not hasattr(page, "get_image_rects"):
            return []
        try:
            from krop.imagerects import image_rects
            raw = image_rects(page, int(xref))
        except Exception:
            return []
        tuples = []
        for item in raw or []:
            rect = item[0] if isinstance(item, (tuple, list)) and item and hasattr(item[0], "x0") else item
            if not hasattr(rect, "x0"):
                continue
            tuples.append((rect.x0, rect.y0, rect.x1, rect.y1))
        crop = getattr(page, "cropbox", None) or page.rect
        return map_image_rects(
            tuples, getattr(page, "rotation", 0) or 0,
            float(crop.width), float(crop.height), VIEW_DPI,
            (self.irect.left(), self.irect.top()))

    currentPageIndex = property(getCurrentPageIndex, setCurrentPageIndex)

    def previousPage(self):
        self.currentPageIndex = self.currentPageIndex-1

    def nextPage(self):
        self.currentPageIndex = self.currentPageIndex+1

    def firstPage(self):
        self.currentPageIndex = 0

    def lastPage(self):
        self.currentPageIndex = self.numPages()-1

    def getImage(self, idx):
        if idx < 0 or idx >= self.numPages():
            return None
        if self._images[idx] is None:
            self._images[idx] = self.cacheImage(idx)
        return self._images[idx]        

    def pageImageSize(self, idx):
        """(width, height) of page idx as shown, without rendering it if possible."""
        if 0 <= idx < len(self._images) and self._images[idx] is not None:
            img = self._images[idx]
            return img.width(), img.height()
        size = self._pageImageSizeFast(idx)
        if size is not None:
            return size
        img = self.getImage(idx)
        return (img.width(), img.height()) if img is not None else (0, 0)

    def _pageImageSizeFast(self, idx):
        return None

    def mousePressEvent(self, event):
        self.selections.mousePressEvent(event)

    def mouseMoveEvent(self, event):
        self.selections.mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.selections.mouseReleaseEvent(event)

    def _ensure_text_redactions(self, doc):
        """Replay recorded regex redactions onto a pymupdf doc once.

        live_copy rebuilds from the source file, so already-deleted text
        has to be applied again. If the text is already gone, redact_doc
        finds nothing and this is a no-op.
        """
        ops = getattr(self, "_text_redact_ops", None)
        if not ops or doc is None:
            return
        seen = getattr(self, "_text_redacted", None)
        if seen is None:
            seen = {}
            self._text_redacted = seen
        sig = tuple(
            (op.get("pattern"), op.get("ignore_case"), op.get("whole_line"),
             tuple(op.get("pages") or []))
            for op in ops)
        if seen.get(id(doc)) == sig:
            return
        from krop.regexstrip import redact_doc
        for op in ops:
            pages = op.get("pages") or None
            redact_doc(doc, op["pattern"], ignore_case=op["ignore_case"],
                       whole_line=op["whole_line"], pages=pages)
        seen[id(doc)] = sig

    def _ensure_toblack_patches(self, doc):
        """Apply recorded flatten-to-black stream patches to a pymupdf doc once."""
        patches = getattr(self, "_toblack_patches", None)
        if not patches or doc is None:
            return
        seen = getattr(self, "_toblack_patched", None)
        if seen is None:
            seen = {}
            self._toblack_patched = seen
        sig = len(patches)
        if seen.get(id(doc)) == sig:
            return
        from krop.toblack import apply_patches
        apply_patches(doc, patches)
        seen[id(doc)] = sig

    def load(self, filename):
        self.reset()
        self.doLoad(filename)
        self._images = [None for i in range(self.numPages())]
        self.firstPage()

    # To be implemented in deriving classes:

    def doLoad(self, filename):
        pass

    def numPages(self):
        return 0

    def isEmpty(self):
        return self.numPages() <= 0

    def cacheImage(self, idx):        
        return None

    def pageGetRotation(self, idx):        
        return 0

    def cropValues(self, idx):
        def adjustForOrientation(cv):
            if r == 90: # Landscape
                return [ cv[1], cv[2], cv[3], cv[0] ]
            elif r == 180: # UpsideDown
                return [ cv[2], cv[3], cv[0], cv[1] ]
            elif r == 270: # Seascape
                return [ cv[3], cv[0], cv[1], cv[2] ]
            else: # r == 0, Portrait
                return cv
        crop_values = self.selections.cropValues(idx)
        r = self.pageGetRotation(idx)
        return [ adjustForOrientation(cv) for cv in crop_values ]


class PopplerViewerItem(AbstractViewerItem):
    """Viewer implementation which uses Poppler to display PDF documents."""
    def reset(self):
        AbstractViewerItem.reset(self)
        self._pdfdoc = None

    def doLoad(self, filename):
        self._pdfdoc = Poppler.Document.load(filename)
        if self._pdfdoc:
            self._pdfdoc.setRenderHint(Poppler.Document.Antialiasing and
                    Poppler.Document.TextAntialiasing)

    def numPages(self):
        if self._pdfdoc is None:    
            return 0
        else:
            return self._pdfdoc.numPages()

    def cacheImage(self, idx):        
        page = self._pdfdoc.page(idx)
        return page.renderToImage(float(VIEW_DPI), float(VIEW_DPI))
        # return page.renderToImage() # default dpi = 72

    def pageGetRotation(self, idx):        
        page = self._pdfdoc.page(idx)
        o = page.orientation()
        if o == page.Landscape:
            return 90
        elif o == page.UpsideDown:
            return 180
        elif o == page.Seascape:
            return 270
        else: # o == page.Portrait
            return 0


class MuPDFViewerItem(AbstractViewerItem):
    """Viewer implementation which uses PyMuPDF to display PDF documents."""
    def reset(self):
        AbstractViewerItem.reset(self)
        self._pdfdoc = None

    def doLoad(self, filename):
        self._pdfdoc = fitz.open(filename)
        # if self._pdfdoc:
        #     self._pdfdoc.setRenderHint(Poppler.Document.Antialiasing and
        #             Poppler.Document.TextAntialiasing)

    def numPages(self):
        if self._pdfdoc is None:    
            return 0
        else:
            return len(self._pdfdoc)

    def cacheImage(self, idx):        
        doc = self._pdfdoc
        if getattr(self, "_preview_doc", None) is not None and getattr(self, "_preview_wanted", None):
            doc = self._preview_doc
        self._ensure_text_redactions(doc)
        self._ensure_toblack_patches(doc)
        page = doc[idx]
        pix = page.get_pixmap(alpha=False, dpi=VIEW_DPI) # default dpi is 72
        try:
            fmt = QImage.Format.Format_RGB888
        except AttributeError:
            fmt = QImage.Format_RGB888
        # Copy: the pixmap buffer dies with pix, and a later working-copy
        # rebuild must not invalidate a QImage that still aliases it.
        return QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy()
        # It might be faster to use samples_ptr but the code results in crashes.
        # https://pymupdf.readthedocs.io/en/latest/tutorial.html
        # pix = page.get_pixmap()
        # set the correct QImage format depending on alpha
        # fmt = QImage.Format_RGBA8888 if pix.alpha else QImage.Format.Format_RGB888
        # return QImage(pix.samples_ptr, pix.width, pix.height, fmt)

    def pageGetRotation(self, idx):        
        page = self._pdfdoc[idx]
        return page.rotation

    def _pageImageSizeFast(self, idx):
        # Same rounding as page.get_pixmap(dpi=VIEW_DPI) in cacheImage.
        try:
            zoom = float(VIEW_DPI) / 72.0
            r = (self._pdfdoc[idx].rect * fitz.Matrix(zoom, zoom)).irect
            return r.width, r.height
        except Exception:
            return None


# determine whether to use PopplerQt or PyMuPDF for rendering
POPPLERQT = 1
PYMUPDF = 2
lib_render = 0

from krop.config import PYQT6

# for PyQt6 use PyMuPDF
if PYQT6:
    try:
        import fitz
        lib_render = PYMUPDF
    except ImportError:
        _msg = "Please install PyMuPDF first (PyQt6 is being used)."\
            "\n\tOn recent versions of Ubuntu, the following should do the trick:"\
            "\n\tsudo apt-get install python3-pymupdf"
        raise RuntimeError(_msg)
else:
    # PyQt5 was requested
    if not '--use-poppler' in sys.argv:
        try:
            import fitz
            lib_render = PYMUPDF
        except ImportError:
            pass
    if not lib_render:
        try:
            from popplerqt5 import Poppler
            lib_render = POPPLERQT
        except ImportError:
            pass
    # complain if no version is available
    if not lib_render:
        _msg = "Please install PyMuPDF or Poppler Qt first (PyQt5 is being used)."\
            "\n\tOn versions of Ubuntu such as 22.04, one of the following should do the trick:"\
            "\n\tsudo apt install python3-fitz"\
            "\n\tsudo apt install python3-poppler-qt5"
        raise RuntimeError(_msg)

if lib_render == PYMUPDF:
    ViewerItem = MuPDFViewerItem
    print("Using PyMuPDF for rendering.", file=sys.stderr)
else:
    ViewerItem = PopplerViewerItem
    print("Using PopplerQt for rendering.", file=sys.stderr)
