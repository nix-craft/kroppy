# -*- coding: utf-8 -*-
"""Analysis dock: per-page color and bit-depth recommendations."""
import threading
import time

from krop.qt import *

try:
    _USER = Qt.ItemDataRole.UserRole
except AttributeError:
    _USER = Qt.UserRole
try:
    _XREF = int(_USER) + 1
except Exception:
    _XREF = 257
_PAGES = _XREF + 1
_STATUS_KEY = _PAGES + 1   # (state, label) last shown in the Status column
STATUS_COL = 6
STATUS_QUEUED = "… queued"
STATUS_ANALYZING = "⏳ analyzing"
STATUS_FIRST_PASS = "first pass"
STATUS_DONE = "✓ done"
STATUS_CHECKING_COLORS = "⏳ checking colors"
STATUS_WAITING_COLORS = "… waiting for colors"
STATUS_FAILED = "⚠ failed"
STATUS_CANCELLED = "cancelled"
_STATUS_LABELS = {
    "queued": STATUS_QUEUED,
    "analyzing": STATUS_ANALYZING,
    "first_pass": STATUS_FIRST_PASS,
    "measuring": "measuring",
    "done": STATUS_DONE,
    "failed": STATUS_FAILED,
    "cancelled": STATUS_CANCELLED,
    "not_analyzed": "not analyzed",
    "checking_colors": STATUS_CHECKING_COLORS,
    "waiting_colors": STATUS_WAITING_COLORS,
}
_STATUS_COLORS = {
    "queued": "#5F6368",
    "analyzing": "#0B57D0",
    "first_pass": "#0B57D0",
    "measuring": "#0B57D0",
    "done": "#1B7F3A",
    "failed": "#B3261E",
    "cancelled": "#5F6368",
    "not_analyzed": "#5F6368",
    "checking_colors": "#0B57D0",
    "waiting_colors": "#5F6368",
}
# Row backgrounds for pages waiting for analysis and pages being analyzed.
# The same light tints are used on every theme, with dark text on tinted
# rows, so they stay readable on dark themes too. Hues (violet, teal)
# differ from the gray, blue, green, red, and orange used for status text.
_ROW_BACKGROUNDS = {"queued": "#EDE4FA", "analyzing": "#00C9B0"}
_ROW_TEXT = "#1A1A1A"
# "first_pass" is a resting state (the cheap scan is done, the full scan is
# not): it counts as queued while Analyze all runs.
_ACTIVE_STATES = ("analyzing", "measuring")
_TINT_KEY = _STATUS_KEY + 1   # tint kind last applied to the row
_ACTIVE_FONT_KEY = _TINT_KEY + 1




def _log_job(event, job, elapsed=None, error=None, result=None, note=None, worker=None):
    """Write one verbose ANALYZE line for a queued or finished job."""
    try:
        from krop.activitylog import is_verbose, log
    except Exception:
        return
    kind = (job or {}).get("kind") or "job"
    # Page scans (first pass / full) and measurements are logged at info level
    # so parallelism can be judged from the sidecar log; previews stay verbose.
    if (kind not in ("page", "measure") or event == "queued") and not is_verbose():
        return
    page = (job or {}).get("page")
    page_s = "p%d" % (int(page) + 1) if page is not None else "p?"
    parts = [event]
    if worker is not None:
        parts.append("w%s" % worker)
    parts.extend([kind, page_s])
    if (job or {}).get("xref") is not None:
        parts.append("xref %s" % job.get("xref"))
    if (job or {}).get("target"):
        parts.append(str(job.get("target")))
    if (job or {}).get("cheap") is True:
        parts.append("cheap")
    elif kind == "page":
        parts.append("full")
    if elapsed is not None:
        parts.append("%.0f ms" % (float(elapsed) * 1000.0))
    if note:
        parts.append(str(note))
    if error is not None:
        parts.append("error %s" % error)
    if isinstance(result, dict):
        if result.get("scan"):
            parts.append("scan %s" % result.get("scan"))
        if result.get("est_bytes") is not None or result.get("bytes") is not None:
            parts.append("bytes %s" % (result.get("est_bytes") or result.get("bytes")))
        if result.get("error_mae") is not None:
            parts.append("mae %s" % result.get("error_mae"))
        if result.get("error_p995") is not None:
            parts.append("p99.5 %s" % result.get("error_p995"))
        if result.get("label"):
            parts.append(str(result.get("label")))
    try:
        log("ANALYZE", " ".join(str(p) for p in parts))
    except Exception:
        pass


_ACTIVITY_ORDER = ("scanning", "measuring", "first pass", "preview")


def _log_skipped_heavy(rec, panel=None):
    """One ANALYZE line per image whose deferred heavy options were not queued."""
    try:
        from krop.activitylog import log
    except Exception:
        return
    seen = getattr(panel, "_skipped_heavy_logged", None)
    if seen is None:
        seen = set()
        if panel is not None:
            panel._skipped_heavy_logged = seen
    if getattr(panel, "_skipped_heavy_gen", None) != getattr(panel, "_ladder_gen", None):
        seen.clear()
        if panel is not None:
            panel._skipped_heavy_gen = getattr(panel, "_ladder_gen", None)
    for im in (rec or {}).get("images") or []:
        info = im.get("skipped_heavy")
        if not info or im.get("xref") in seen:
            continue
        seen.add(im.get("xref"))
        try:
            log("ANALYZE", "p%s xref %s skipped %d heavy options (%s): %s passed the error limit and won (%s bytes)" % (
                im.get("page") or (rec or {}).get("page") or "?", im.get("xref"),
                len(info.get("targets") or []), ", ".join(info.get("targets") or []),
                info.get("winner"), info.get("winner_bytes")))
        except Exception:
            pass


def _job_activity(job):
    """Short word for what a worker is doing with this job."""
    kind = (job or {}).get("kind")
    if kind == "page":
        return "first pass" if job.get("cheap") else "scanning"
    if kind == "measure":
        return "measuring"
    if kind == "preview":
        return "preview"
    return str(kind or "working")


def format_active_work(items):
    """'scanning p5 · measuring p7, p8, p9 · first pass p10' from (activity, 0-based page) pairs."""
    groups = {}
    for activity, page in items or []:
        pages = groups.setdefault(str(activity), set())
        if page is not None:
            pages.add(int(page) + 1)
    names = [n for n in _ACTIVITY_ORDER if n in groups] + sorted(n for n in groups if n not in _ACTIVITY_ORDER)
    parts = []
    for name in names:
        pages = sorted(groups[name])
        parts.append("%s %s" % (name, ", ".join("p%d" % p for p in pages)) if pages else name)
    return " \u00b7 ".join(parts)


def _page_list(pages, fallback):
    values = pages or ([fallback] if fallback else [])
    return ",".join(str(int(p)) for p in values)


def _blocker_xref(blocker):
    import re
    if not blocker or blocker.get("kind") != "image":
        return None
    match = re.search(r"xref\s+(\d+)", blocker.get("text") or "")
    return int(match.group(1)) if match else None

try:
    _SINGLE = QAbstractItemView.SelectionMode.SingleSelection
    _ROWS = QAbstractItemView.SelectionBehavior.SelectRows
    _FOCUS = Qt.FocusPolicy.StrongFocus
except AttributeError:
    _SINGLE = QAbstractItemView.SingleSelection
    _ROWS = QAbstractItemView.SelectRows
    _FOCUS = Qt.StrongFocus


# Trees with this many page rows refresh whole-tree layout at most every
# BIG_TREE_DELAY_MS instead of on every arriving page result.
BIG_TREE_ROWS = 200
BIG_TREE_DELAY_MS = 400

class AnalyzeJob(QThread):
    counted = pyqtSignal(int)
    page_ready = pyqtSignal(object)
    image_ready = pyqtSignal(object)
    done = pyqtSignal(object)

    def __init__(self, path, focus=0, threshold=None):
        QThread.__init__(self)
        self.path = path
        self.cancel = threading.Event()
        self.yield_to = None
        self.threshold = threshold
        self._focus = int(focus or 0)
        self._lock = threading.Lock()

    def set_focus(self, index):
        with self._lock:
            self._focus = max(0, int(index))

    def _focus_value(self):
        with self._lock:
            return self._focus

    def run(self):
        try:
            from krop.analyze import analyze_file, missing_message

            def on_start(count):
                if not self.cancel.is_set():
                    self.counted.emit(int(count))

            def on_page(rec):
                if not self.cancel.is_set():
                    self.page_ready.emit(rec)

            def on_image(im):
                if not self.cancel.is_set():
                    self.image_ready.emit(im)

            import pymupdf
            doc = pymupdf.open(self.path)
            try:
                try:
                    count = doc.page_count
                except Exception:
                    count = len(doc)
            finally:
                doc.close()
            result = {"count": int(count)}
            if not self.cancel.is_set():
                self.counted.emit(int(count))
        except Exception as exc:
            import traceback
            tb = traceback.format_exc()
            message = None
            missing = getattr(exc, "packages", None)
            try:
                from krop.analyze import missing_message
                message = missing_message(exc)
            except Exception:
                if isinstance(exc, ModuleNotFoundError):
                    name = getattr(exc, "name", None) or "unknown"
                    pip = "Pillow" if name == "PIL" else name
                    message = "Missing package: %s. Install it with: pip install %s" % (pip, pip)
                    missing = [pip]
            result = {"error": tb, "message": message, "missing": missing}
        if not self.cancel.is_set() and isinstance(result, dict) and result.get("error"):
            self.done.emit(result)


def _run_queued(payload):
    kind = payload.get("kind")
    if not payload.get("path"):
        return None
    if kind == "cleanup":
        from krop.imagetarget import cleanup_file_image
        return cleanup_file_image(
            payload["path"], payload["xref"], payload["target"],
            payload.get("stored") or 0, payload.get("filt") or "",
            payload.get("opts"), dpi=payload.get("dpi") or 600)
    if kind == "measure":
        from krop.imagetarget import encode_file_image
        return encode_file_image(
            payload["path"], payload["xref"], payload["target"],
            payload.get("stored") or 0, payload.get("filt") or "")
    if kind == "preview":
        from krop.imagehighlight import VIEW_DPI
        from krop.imagetarget import encode_file_image
        from krop.pdfimage import cached_encoded, cached_stages, render_page_array
        from krop.desky import stages_format
        entry = encode_file_image(
            payload["path"], payload["xref"], payload["target"],
            payload.get("stored") or 0, payload.get("filt") or "")
        encoded = cached_encoded(payload["path"], payload["xref"], payload["target"])
        stages = list(cached_stages(payload["path"], payload["xref"], payload["target"]))
        rendered = None
        if encoded:
            try:
                rgb, install_s, render_s, page_i = render_page_array(
                    payload["path"], payload["xref"], encoded, dpi=VIEW_DPI)
                stages.append(("install", install_s))
                stages.append(("render", render_s))
                rendered = {"page": int(page_i), "rgb": rgb}
            except Exception:
                rendered = None
        return {
            "entry": entry,
            "encoded": encoded,
            "rendered": rendered,
            "stages": stages_format(stages),
        }
    return None


class _P0Job(QThread):
    """One chosen target, started immediately so it does not wait on the ladder."""
    done = pyqtSignal(object)

    def __init__(self, payload):
        QThread.__init__(self)
        self.payload = payload

    def run(self):
        import time
        started = time.perf_counter()
        error = None
        result = None
        try:
            result = _run_queued(self.payload)
        except Exception as exc:
            error = exc
        self.done.emit({
            "payload": self.payload, "result": result, "error": error,
            "elapsed": time.perf_counter() - started, "p0": True,
        })


class _WorkThread(QThread):
    """One worker. Each pick re-reads which page and which target matter now."""
    done = pyqtSignal(object)
    started_work = pyqtSignal()

    def __init__(self, scheduler, wake, stop, worker_id=1):
        QThread.__init__(self)
        self.scheduler = scheduler
        self.wake = wake
        self.stop = stop
        self.worker_id = int(worker_id or 1)

    def run(self):
        token = "w%s" % self.worker_id
        while not self.stop.is_set():
            job = self.scheduler.pop()
            if job is None:
                self.wake.wait(0.25)
                self.wake.clear()
                continue
            if self.scheduler.should_pause(job):
                self.scheduler.add(job.get("_key"), job)
                if self.scheduler.tier(job) is None:
                    self.wake.wait(0.05)
                continue
            self.scheduler.set_running(job.get("_tier"), job.get("page"), token=token,
                                       activity=_job_activity(job))
            result = None
            paused = False
            error = None
            started = time.monotonic()
            try:
                self.started_work.emit()
            except RuntimeError:
                pass
            _log_job("started", job, worker=self.worker_id)
            try:
                if job.get("kind") == "page":
                    workers = int(getattr(self.scheduler, "workers", 1) or 1)
                    if workers > 1:
                        from krop.workpool import run_page_job
                        result = run_page_job(job, workers=workers)
                    else:
                        from krop.analyze import analyze_page
                        def pause(job=job):
                            return self.scheduler.should_pause(job)
                        result = analyze_page(
                            job.get("path"), job.get("page"),
                            threshold=job.get("threshold"), defer_heavy=True,
                            cheap=bool(job.get("cheap")), pause=pause)
                        if result is None and error is None:
                            paused = True
                            self.scheduler.add(job.get("_key"), job)
                else:
                    result = _run_queued(job)
            except Exception as exc:
                error = exc
                result = None
            elapsed = time.monotonic() - started
            delivery = None
            if paused and error is None:
                self.scheduler.clear_running(token)
            else:
                delivery = self.scheduler.finish_running(token, job.get("page"), _job_activity(job))
            if paused and error is None:
                _log_job("cancelled", job, elapsed=elapsed, note="preempted", worker=self.worker_id)
                self.wake.set()
                continue
            self.scheduler.note_finished(job.get("_key"))
            if error is not None:
                _log_job("error", job, elapsed=elapsed, error=error, result=result, worker=self.worker_id)
            else:
                _log_job("finished", job, elapsed=elapsed, result=result, worker=self.worker_id)
            self.done.emit({
                "payload": job, "result": result, "error": error, "elapsed": elapsed,
                "_delivery": delivery,
            })
            self.wake.set()


class _LadderJob(QThread):
    """Measure JPEG and palette options away from the UI thread."""
    ready = pyqtSignal(object)

    def __init__(self, path, xref, share, candidates, stored, filt, threshold, width, height, gen):
        QThread.__init__(self)
        self.path = path
        self.xref = xref
        self.share = share
        self.candidates = candidates
        self.stored = stored
        self.filt = filt
        self.threshold = threshold
        self.width = width
        self.height = height
        self.gen = gen

    def run(self):
        filled = self.candidates
        try:
            from krop.imagetarget import fill_pending_file
            filled = fill_pending_file(
                self.path, self.xref, self.candidates, self.stored, self.filt,
                self.threshold, self.width, self.height)
        except Exception:
            filled = self.candidates
        self.ready.emit({
            "xref": self.xref, "share": self.share, "candidates": filled, "gen": self.gen,
        })


class _EncodeJob(QThread):
    """Trial-encode one image candidate away from the UI thread."""
    ready = pyqtSignal(object)

    def __init__(self, path, xref, target_id, stored, filt, token, share):
        QThread.__init__(self)
        self.path = path
        self.xref = xref
        self.target_id = target_id
        self.stored = stored
        self.filt = filt
        self.token = token
        self.share = share

    def run(self):
        result = None
        error = None
        try:
            from krop.imagetarget import encode_file_image
            result = encode_file_image(self.path, self.xref, self.target_id, self.stored, self.filt)
        except Exception as exc:
            error = str(exc)
        self.ready.emit({
            "xref": self.xref, "share": self.share, "target": self.target_id,
            "token": self.token, "result": result, "error": error,
        })



def _enum(owner, group, name):
    g = getattr(owner, group, None)
    if g is not None and hasattr(g, name):
        return getattr(g, name)
    return getattr(owner, name)


_STATE_SELECTED = _enum(QStyle, "StateFlag", "State_Selected")
_STATE_HOVER = _enum(QStyle, "StateFlag", "State_MouseOver")
_STATE_FOCUS = _enum(QStyle, "StateFlag", "State_HasFocus")
_FONT_ROLE = _enum(Qt, "ItemDataRole", "FontRole")
_ACTIVE_EDGE = "#003D36"


def _index_is_active(index):
    if not index.isValid() or index.parent().isValid():
        return False
    status = index.model().index(index.row(), STATUS_COL, index.parent())
    return status.data(_TINT_KEY) == "analyzing"


class _ActiveRowDelegate(QStyledItemDelegate):


    def paint(self, painter, option, index):
        if not _index_is_active(index):
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        selected = bool(opt.state & _STATE_SELECTED)
        opt.state &= ~(_STATE_SELECTED | _STATE_HOVER | _STATE_FOCUS)
        opt.font.setBold(True)
        bold = QFont(opt.font)
        bold.setBold(True)
        opt.font = bold
        painter.save()
        painter.fillRect(opt.rect, QColor(_ROW_BACKGROUNDS["analyzing"]))
        for role in ("Text", "WindowText"):
            palette_role = _enum(QPalette, "ColorRole", role)
            opt.palette.setColor(palette_role, QColor(_ROW_TEXT))
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(_enum(QStyle, "ControlElement", "CE_ItemViewItem"), opt, painter, widget)

        rect = opt.rect
        painter.fillRect(QRect(rect.left(), rect.top(), rect.width(), 2), QColor(_ACTIVE_EDGE))
        painter.fillRect(QRect(rect.left(), rect.bottom() - 1, rect.width(), 2), QColor(_ACTIVE_EDGE))
        if selected:
            # A second, dashed line inside the border keeps the selection visible
            # without replacing the active color.
            pen = QPen(QColor("#FFFFFF"))
            pen.setWidth(1)
            pen.setStyle(_enum(Qt, "PenStyle", "DashLine"))
            painter.setPen(pen)
            painter.drawLine(rect.left(), rect.bottom() - 3, rect.right(), rect.bottom() - 3)
        painter.restore()


class _AnalysisTree(QTreeWidget):
    def drawBranches(self, painter, rect, index):
        if not _index_is_active(index):
            return super().drawBranches(painter, rect, index)
        painter.save()
        painter.fillRect(rect, QColor(_ROW_BACKGROUNDS["analyzing"]))
        painter.fillRect(QRect(rect.left(), rect.top(), rect.width(), 2), QColor(_ACTIVE_EDGE))
        painter.fillRect(QRect(rect.left(), rect.bottom() - 1, rect.width(), 2), QColor(_ACTIVE_EDGE))
        painter.fillRect(QRect(rect.left(), rect.top(), 5, rect.height()), QColor(_ACTIVE_EDGE))
        painter.restore()
        # Draw the expand arrow without the selection background.
        opt = QStyleOptionViewItem()
        opt.initFrom(self)
        opt.rect = rect
        if self.model().hasChildren(index):
            opt.state |= _enum(QStyle, "StateFlag", "State_Children")
            opt.state |= _enum(QStyle, "StateFlag", "State_Item")
            opt.state &= ~_STATE_SELECTED
            if self.isExpanded(index):
                opt.state |= _enum(QStyle, "StateFlag", "State_Open")
            self.style().drawPrimitive(_enum(QStyle, "PrimitiveElement", "PE_IndicatorBranch"), opt, painter, self)


class AnalysisPanel(QDockWidget):
    page_requested = pyqtSignal(int)
    focus_changed = pyqtSignal(int)
    threshold_changed = pyqtSignal(float)
    highlight_requested = pyqtSignal(int)
    preview_changed = pyqtSignal()
    cleanup_job_finished = pyqtSignal(object, object, object)
    cleanup_invalidated = pyqtSignal(object)

    def __init__(self, parent=None):
        QDockWidget.__init__(self, "Analysis", parent)
        self.setObjectName("analysisDock")
        self._follow_page = None
        self._selecting = False
        self._pending_nav = None
        self._path = None
        self._data = None
        self._choices = {}
        self._document_target = "recommended"
        self._bulk_active = False
        self._bulk_status = ""
        self._manual_xrefs = set()
        self._encoded = {}
        self._tokens = {}
        self._encode_jobs = []
        self._ladder_queue = []
        self._ladder_job = None
        self._ladder_gen = 0
        self._ladder_seen = set()
        self._urgent = None
        from krop.scheduler import Scheduler
        from krop.workpool import default_worker_count
        self._worker_count = default_worker_count()
        self._scheduler = Scheduler(workers=self._worker_count, lazy=True)
        self._wake = threading.Event()
        self._work_stop = threading.Event()
        self._workers = []
        self._worker = None
        self._start_workers()
        self._p0_jobs = []
        self._preview_timeout_ms = 15000
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.timeout.connect(self._on_preview_timeout)
        self._watch = None
        self._idle_timer = QTimer(self)
        self._idle_timer.setInterval(400)
        self._idle_timer.timeout.connect(self._submit_available)
        self._idle_timer.start()
        self._activity_seen = None
        self._activity_timer = QTimer(self)
        self._activity_timer.setInterval(120)
        self._activity_timer.timeout.connect(self._poll_activity)
        self._activity_timer.start()
        body = QWidget()
        layout = QVBoxLayout(body)
        self.summary = QLabel("Open a PDF to analyze it.")
        self.summary.setWordWrap(True)
        self.summary.setObjectName("analysisSummary")
        layout.addWidget(self.summary)
        threshold_row = QHBoxLayout()
        threshold_row.addWidget(QLabel("Mean error ≤"))
        self.errorBox = QDoubleSpinBox()
        self.errorBox.setObjectName("analysisError")
        self.errorBox.setRange(0.0, 64.0)
        self.errorBox.setDecimals(1)
        self.errorBox.setSingleStep(1.0)
        self.errorBox.setToolTip("Mean absolute error allowed when choosing a smaller image encoding, on a 0-255 scale. The maximum error must also stay within max(16, 4× this value).")
        stored = QSettings().value("Analysis/ErrorThreshold", "")
        try:
            initial = float(stored) if stored not in ("", None) else 4.0
        except (TypeError, ValueError):
            initial = 4.0
        self.errorBox.blockSignals(True)
        self.errorBox.setValue(initial)
        self.errorBox.blockSignals(False)
        self._threshold_timer = QTimer(self)
        self._threshold_timer.setSingleShot(True)
        self._threshold_timer.timeout.connect(self._emit_threshold)
        self.errorBox.valueChanged.connect(lambda _v: self._threshold_timer.start(400))
        threshold_row.addWidget(self.errorBox)
        threshold_row.addWidget(QLabel("MAE"))
        self.previewBox = QCheckBox("Preview target")
        self.previewBox.setObjectName("previewTarget")
        self.previewBox.setChecked(True)
        self.previewBox.setToolTip("Draw each image as its chosen target on the page. Hold Alt to compare with the original.")
        self.previewBox.toggled.connect(lambda _v: self.preview_changed.emit())
        threshold_row.addWidget(self.previewBox)
        threshold_row.addStretch(1)
        layout.addLayout(threshold_row)
        doc_row = QHBoxLayout()
        doc_row.addWidget(QLabel("Target for all images"))
        self.documentTarget = QComboBox()
        self.documentTarget.setObjectName("analysisDocumentTarget")
        self.documentTarget.setToolTip(
            "Apply one storage target to every image in the document. "
            "The chosen target is applied even if it is over the error limit; "
            "the dropdown marks that row and the log records the numbers. "
            "A target that is unavailable for an image falls back to that "
            "image's recommended target. You can still change individual "
            "images afterward. Recommended (per image) picks the smallest "
            "safe target for each image.")
        self._fill_document_target()
        self.documentTarget.currentIndexChanged.connect(self._on_document_target)
        doc_row.addWidget(self.documentTarget, 1)
        layout.addLayout(doc_row)
        self.bulkProgress = QProgressBar()
        self.bulkProgress.setObjectName("analysisBulkProgress")
        self.bulkProgress.setTextVisible(True)
        self.bulkProgress.setFormat("%v of %m images")
        self.bulkProgress.setVisible(False)
        layout.addWidget(self.bulkProgress)
        self.tree = _AnalysisTree()
        self.tree.setItemDelegate(_ActiveRowDelegate(self.tree))
        self.tree.setObjectName("analysisTree")
        self.tree.setHeaderLabels(["Page", "Label", "Target", "Images", "Blockers", "Size", "Status"])
        self.tree.headerItem().setToolTip(2, (
            "On a page row, a short label for the page as a whole: color, gray-8, "
            "bw-1, and similar. On an image, the dropdown is the storage format "
            "written when you Save. The default is Recommended: the smallest "
            "encoding that stays under the mean-error limit. keep is the original "
            "stream, left unchanged. Orange choices are over the error limit; "
            "you can still pick one."
        ))
        self.tree.setUniformRowHeights(False)
        self.tree.setColumnWidth(0, 44)
        self.tree.setColumnWidth(1, 80)
        self.tree.setColumnWidth(2, 72)
        self.tree.setColumnWidth(3, 56)
        self.tree.setColumnWidth(4, 64)
        self.tree.setColumnWidth(5, 72)
        self.tree.setColumnWidth(STATUS_COL, 100)
        header = self.tree.header()
        try:
            interactive = QHeaderView.ResizeMode.Interactive
        except AttributeError:
            interactive = QHeaderView.Interactive
        header.setStretchLastSection(False)
        for col in range(self.tree.columnCount()):
            header.setSectionResizeMode(col, interactive)
        self.tree.header().sectionResized.connect(self._on_section_resized)
        self.tree.viewport().installEventFilter(self)
        self.tree.header().installEventFilter(self)
        self.tree.setSelectionMode(_SINGLE)
        self.tree.setSelectionBehavior(_ROWS)
        self.tree.setFocusPolicy(_FOCUS)
        # currentItemChanged covers keyboard up/down and a click that changes
        # the selection. itemClicked and itemPressed also fire for a click on
        # the row that is already selected, which currentItemChanged does not.
        self.tree.currentItemChanged.connect(self._on_current_changed)
        self.tree.itemClicked.connect(self._on_clicked)
        self.tree.itemPressed.connect(self._on_clicked)
        self.tree.itemSelectionChanged.connect(self._on_selection_changed)
        self.tree.itemExpanded.connect(self._on_page_expanded)
        layout.addWidget(self.tree)
        self.legend = QLabel("bright teal = working now, light violet = queued; … queued, ⏳ analyzing, first pass, measuring N/M, ✓ done, ⚠ failed; orange = error over limit; measuring… = a target size still being computed")
        self.legend.setObjectName("analysisLegend")
        self.legend.setWordWrap(True)
        layout.addWidget(self.legend)
        self.backgroundBox = QCheckBox("Analyze other pages in background")
        self.backgroundBox.setObjectName("analyzeBackground")
        self.backgroundBox.setChecked(True)
        self.backgroundBox.setToolTip("Other pages are scanned only while you are idle, nearest page first. The page on screen always comes first.")
        self.backgroundBox.toggled.connect(self._toggle_background)
        layout.addWidget(self.backgroundBox)
        self.analyzeAllButton = QPushButton("Analyze all")
        self.analyzeAllButton.setObjectName("analyzeAll")
        self.analyzeAllButton.setToolTip(
            "Opening a file runs only the quick first pass on each page; its target "
            "is an estimate. The page on screen is measured in full. Analyze all "
            "measures every page now, using all workers.")
        self.analyzeAllButton.clicked.connect(self.toggle_analyze_all)
        self._manual_running = False
        self._manual_prepared = False
        self._manual_started = False
        self._manual_done = False
        self._manual_button_text = None
        layout.addWidget(self.analyzeAllButton)
        self.setWidget(body)

    def analyze_all(self, *_args):
        """Full scan and measurement of every page (lazy mode otherwise skips them)."""
        try:
            if getattr(self, "_scheduler", None) is None:
                return
            if not getattr(self, "_manual_started", False):
                self.start_manual_analysis()
                return
            self._manual_running = True
            self._cancelled = False
            self._scheduler.set_analyze_all(True)
            try:
                from krop.activitylog import log
                log("ANALYZE", "analyze all requested: full scan and measurement of every page")
            except Exception:
                pass
            if getattr(self, "_wake", None) is not None:
                self._wake.set()
            if self._path:
                self._submit_available()
            self._refresh_progress()
            self._update_manual_button()
        except Exception as err:
            self._log_p0("analyze all failed: %r" % (err,), err)

    # ---- color checks are part of Analyze all -----------------------------
    def _color_win(self):
        win = self.parent()
        return win if hasattr(win, "viewer") else None

    def _color_start(self):
        win = self._color_win()
        if win is None:
            return
        try:
            from krop.textgroups import analysis_color_start
            analysis_color_start(win)
        except Exception:
            pass

    def _colors_pending(self):
        win = self._color_win()
        if win is None:
            return False
        try:
            from krop.textgroups import analysis_colors_pending
            return bool(analysis_colors_pending(win))
        except Exception:
            return False

    def color_scan_changed(self):
        """Color results arrived or a color scan ended."""
        if getattr(self, "_color_wait", False) and not self._colors_pending():
            self._color_wait = False
            if getattr(self, "_finalized", False):
                # Analysis was already finished; the color checks were the rest.
                self._manual_running = False
                self._manual_done = True
                self._update_manual_button()
            else:
                self._maybe_final()
        if getattr(self, "_manual_running", False) or getattr(self, "_color_wait", False):
            self._update_manual_button()
        if getattr(self, "_manual_started", False):
            self._refresh_page_status()
        else:
            self._activity_seen = None
            self._poll_activity()

    def toggle_analyze_all(self, *_args):
        """The Analyze all button: start or resume, or stop while running."""
        if getattr(self, "_manual_running", False) or getattr(self, "_color_wait", False):
            self.stop_manual_analysis()
        else:
            self.start_manual_analysis()

    def start_manual_analysis(self):
        result = self._start_manual_analysis_body()
        try:
            from krop import memlog
            if not memlog.is_active("analysis") and (getattr(self, "_manual_running", False)
                                                     or getattr(self, "_color_wait", False)):
                memlog.begin("analysis", "analyze all")
                panel = self
                memlog.watch("analysis", lambda: bool(getattr(panel, "_manual_running", False)
                                                      or getattr(panel, "_color_wait", False)))
        except Exception:
            pass
        return result

    def _start_manual_analysis_body(self):
        """Start analysis of the current file, or resume it where it stopped."""
        win = self.parent()
        if getattr(self, "_manual_done", False):
            return
        self._manual_running = True
        self._cancelled = False
        if getattr(self, "_finalized", False) and getattr(self, "_manual_started", False):
            # Analysis itself is finished; only the color checks need redoing
            # (Keep white changed).
            self._color_start()
            if not self._colors_pending():
                self._manual_running = False
                self._manual_done = True
            else:
                self._color_wait = True
            self._update_manual_button()
            return
        self._color_start()
        if getattr(self, "_manual_started", False) and getattr(self, "_scheduler", None) is not None \
                and self._scheduler.page_count > 0:
            # Resume: finished pages stay; only the rest is scanned.
            self._scheduler.set_analyze_all(True)
            try:
                from krop.activitylog import log
                log("ANALYZE", "analyze all resumed")
            except Exception:
                pass
            self._wake.set()
            # Measurements dropped by Stop are still pending; queue them again.
            self._queue_pending_ladder()
            self._submit_available()
            self._refresh_progress()
        else:
            path = getattr(win, "_analysis_source", None) or getattr(win, "fileName", None)
            viewer = getattr(win, "viewer", None)
            if not path or viewer is None or viewer.isEmpty() or not hasattr(win, "startAnalysis"):
                self._manual_running = False
                self._update_manual_button()
                return
            try:
                from krop.activitylog import log
                log("ANALYZE", "analyze all requested: full scan and measurement of every page")
            except Exception:
                pass
            win.startAnalysis(path)
        self._update_manual_button()

    def stop_manual_analysis(self):
        """Stop scanning. Finished results stay; queued page scans and queued
        ladder measurements are dropped (measurements the user asked for stay).
        Color checks started by this run stop too; checked pages are kept."""
        self._manual_running = False
        self._color_wait = False
        win = self._color_win()
        if win is not None:
            try:
                from krop.textgroups import analysis_color_stop
                analysis_color_stop(win)
            except Exception:
                pass
        sched = getattr(self, "_scheduler", None)
        if sched is not None:
            sched.set_analyze_all(False)
            sched.drop_queued_pages()
            sched.drop_queued_measures()
        try:
            from krop.activitylog import log
            done, total = self._manual_counts()
            log("ANALYZE", "analyze all stopped at %d/%d pages" % (done, total))
        except Exception:
            pass
        self._refresh_page_status()
        self._update_manual_button()

    def reset_manual(self):
        """A new file was loaded: forget the previous file's analysis."""
        self._manual_running = False
        self._manual_prepared = False
        self._manual_started = False
        self._manual_done = False
        self._color_wait = False
        self._path = None
        self._pages = {}
        self._data = None
        self._finalized = False
        self._failed = False
        self._cancelled = False
        # Late results from the previous file carry the old generation and are dropped.
        self._ladder_gen = getattr(self, "_ladder_gen", 0) + 1
        if getattr(self, "_scheduler", None) is not None:
            self._scheduler.configure(0, 0)
            self._scheduler.drop_queued_pages()
        self._selecting = True
        try:
            self.tree.clear()
        finally:
            self._selecting = False
        self.summary.setText("Not analyzed yet. Click Analyze all to analyze this file.")
        self._update_manual_button(force=True)

    def show_manual_state(self):
        """The dock was opened: show existing results, or a cheap not-analyzed state."""
        if not getattr(self, "_manual_started", False) and not getattr(self, "_manual_prepared", False):
            win = self.parent()
            viewer = getattr(win, "viewer", None)
            if getattr(win, "fileName", "") and viewer is not None and not viewer.isEmpty():
                self.summary.setText("Not analyzed yet. Click Analyze all to analyze this file.")
            else:
                self.summary.setText("Open a PDF to analyze it.")
        if not getattr(self, "_manual_started", False) and self.tree.topLevelItemCount() == 0:
            self._list_unanalyzed_pages()
        self._update_manual_button()

    def _list_unanalyzed_pages(self):
        """List every page as 'not analyzed' without starting any analysis.

        Since analysis became manual, page rows were only made by begin(),
        which runs when Analyze all starts, so the opened panel was blank.
        """
        win = self.parent()
        viewer = getattr(win, "viewer", None)
        if viewer is None or viewer.isEmpty() or not getattr(win, "fileName", ""):
            return
        count = int(viewer.numPages())
        rows = []
        index = {}
        for number in range(1, count + 1):
            row = QTreeWidgetItem([str(number), "", "", "", "", "", ""])
            row.setData(0, _USER, number)
            self._set_page_status(row, "not_analyzed")
            rows.append(row)
            index[number] = row
        self._selecting = True
        self.tree.setUpdatesEnabled(False)
        try:
            self.tree.addTopLevelItems(rows)
        finally:
            self.tree.setUpdatesEnabled(True)
            self._selecting = False
        self._row_index = index
        self._fit_content_columns()

    def _manual_counts(self):
        sched = getattr(self, "_scheduler", None)
        if sched is None:
            return 0, 0
        # A page counts as done only once it is fully scanned and measured.
        done = 0
        known = None
        win = self._color_win()
        if win is not None and isinstance(getattr(win, "_toblack_inspect", None), dict):
            known = win._toblack_inspect
        for index in range(int(sched.page_count or 0)):
            if sched.scanned.get(index) == "error":
                ok = True
            else:
                ok = self._page_is_complete((self._pages or {}).get(index + 1))
            # A page counts once it is analyzed and its colors are checked.
            if ok and known is not None and index not in known:
                ok = False
            if ok:
                done += 1
        return done, int(sched.page_count or 0)

    def _update_manual_button(self, force=False):
        button = getattr(self, "analyzeAllButton", None)
        if button is None:
            return
        if getattr(self, "_manual_running", False) or getattr(self, "_color_wait", False):
            done, total = self._manual_counts()
            text = "Stop  %d/%d" % (done, total) if total else "Stop"
            tip = "Analysis is running. Click to stop it; finished pages are kept."
            fraction = (float(done) / total) if total else 0.0
            edge = "%.4f" % fraction
            # Translucent fill so the label stays readable on light and dark themes.
            fill = "rgba(66, 133, 244, 80)"
            style = ("QPushButton { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
                     "stop:0 %s, stop:%s %s, "
                     "stop:%s palette(button), stop:1 palette(button)); }" % (fill, edge, fill, edge))
        else:
            text = "Analyze all"
            tip = ("Analyze every page of this file. Click again to stop; "
                   "finished pages are kept and a later click resumes.")
            style = ""
        state = (text, style, getattr(self, "_manual_done", False))
        if not force and state == getattr(self, "_manual_button_text", None):
            return
        self._manual_button_text = state
        button.setText(text)
        button.setToolTip(tip)
        button.setStyleSheet(style)
        button.setEnabled(not getattr(self, "_manual_done", False))

    def _toggle_background(self, enabled):
        self._scheduler.set_background(bool(enabled))
        self._wake.set()
        self._submit_available()
        self._refresh_progress()

    def _start_workers(self):
        from krop.workpool import default_worker_count
        count = max(1, int(getattr(self, "_worker_count", 0) or default_worker_count()))
        self._worker_count = count
        if getattr(self, "_scheduler", None) is not None:
            self._scheduler.set_workers(count)
        if getattr(self, "_workers", None) and any(w.isRunning() for w in self._workers):
            return
        self._workers = []
        for index in range(count):
            worker = _WorkThread(self._scheduler, self._wake, self._work_stop, worker_id=index + 1)
            worker.done.connect(self._on_work)
            worker.started_work.connect(self._poll_activity)
            worker.start()
            self._workers.append(worker)
        self._worker = self._workers[0] if self._workers else None
        if not getattr(self, "_pool_warm_started", False):
            self._pool_warm_started = True
            def _warm(count=count):
                try:
                    from krop.workpool import warm_pool
                    warm_pool(count)
                except Exception:
                    pass
            threading.Thread(target=_warm, name="kroppy-pool-warm", daemon=True).start()

    def stop_workers(self, timeout=2000):
        """Ask every analysis worker to exit and wait briefly."""
        if getattr(self, "_work_stop", None) is not None:
            self._work_stop.set()
        if getattr(self, "_wake", None) is not None:
            self._wake.set()
        seen = []
        for worker in list(getattr(self, "_workers", None) or []):
            seen.append(worker)
            try:
                worker.wait(timeout)
            except Exception:
                pass
        worker = getattr(self, "_worker", None)
        if worker is not None and worker not in seen:
            try:
                worker.wait(timeout)
            except Exception:
                pass
        try:
            from krop.workpool import close_pool
            close_pool()
        except Exception:
            pass

    def eventFilter(self, obj, event):
        try:
            resize = QEvent.Type.Resize
        except AttributeError:
            resize = QEvent.Resize
        if event.type() == resize:
            self._widen_child_rows()
        return False

    def target_combo(self, item):
        """The target dropdown for an image row, whether it sits in a column or a full-width host."""
        if item is None:
            return None
        widget = self.tree.itemWidget(item, 2)
        if isinstance(widget, QComboBox):
            return widget
        host = self.tree.itemWidget(item, 0)
        if host is not None:
            combo = host.findChild(QComboBox)
            if combo is not None:
                return combo
        return None

    def _host_child_row(self, child, text, combo=None):
        """Lay a child row across the panel: detail (and optional dropdown) use the full width."""
        index = self.tree.indexFromItem(child)
        self.tree.setFirstColumnSpanned(index.row(), index.parent(), True)
        host = QWidget()
        host.setObjectName("imageTargetRow")
        layout = QHBoxLayout(host)
        layout.setContentsMargins(2, 1, 6, 1)
        layout.setSpacing(8)
        detail = QLabel(text or "")
        detail.setObjectName("imageDetail")
        detail.setWordWrap(True)
        detail.setToolTip(text or "")
        try:
            expanding = QSizePolicy.Policy.Expanding
            preferred = QSizePolicy.Policy.Preferred
        except AttributeError:
            expanding = QSizePolicy.Expanding
            preferred = QSizePolicy.Preferred
        detail.setSizePolicy(QSizePolicy(expanding, preferred))
        layout.addWidget(detail, 1)
        if combo is not None:
            combo.setMinimumWidth(160)
            layout.addWidget(combo, 0)
        self.tree.setItemWidget(child, 0, host)
        self._widen_child_host(child, host)
        self._widen_child_rows()

    def _widen_child_host(self, child, host):
        """Size one new spanned row now; the whole-tree pass may be throttled."""
        tree = self.tree
        viewport = tree.viewport()
        view_w = viewport.width() if viewport is not None else tree.width()
        # Child rows sit one indentation in; visualItemRect is O(rows) here.
        left = tree.indentation()
        width = max(80, view_w - int(left) - 2)
        if host.width() != width:
            host.setFixedWidth(width)

    def _widen_child_rows(self):
        """Spanned item widgets otherwise stay as wide as column 0 (the page number)."""
        self._throttled("widen", self._widen_child_rows_now)

    def _widen_child_rows_now(self):
        tree = getattr(self, "tree", None)
        if tree is None:
            return
        viewport = tree.viewport()
        view_w = viewport.width() if viewport is not None else tree.width()
        self._fit_columns_to_viewport(view_w)
        for i in range(tree.topLevelItemCount()):
            row = tree.topLevelItem(i)
            if row is None:
                continue
            for j in range(row.childCount()):
                child = row.child(j)
                host = tree.itemWidget(child, 0)
                if host is None:
                    continue
                rect = tree.visualItemRect(child)
                left = rect.x() if rect.isValid() else tree.indentation()
                width = max(80, view_w - int(left) - 2)
                if host.width() != width:
                    host.setFixedWidth(width)
                hint = host.sizeHint()
                if hint.height() < 20:
                    hint.setHeight(24)
                child.setSizeHint(0, hint)

    def _throttled(self, name, fn, delay_ms=BIG_TREE_DELAY_MS):
        """Run fn now on small trees; on big ones at most once per delay_ms.

        Whole-tree passes (column fit, status refresh) cost O(rows), and page
        results arrive one by one, so running them per result is O(rows^2) on
        the GUI thread and freezes the window on files with a thousand pages.
        A skipped call is not lost: a timer runs fn once the delay is over.
        """
        tree = getattr(self, "tree", None)
        if tree is None or tree.topLevelItemCount() < BIG_TREE_ROWS:
            fn()
            return
        pending = getattr(self, "_throttle_pending", None)
        if pending is None:
            pending = self._throttle_pending = set()
        last = getattr(self, "_throttle_last", None)
        if last is None:
            last = self._throttle_last = {}
        if name in pending:
            return
        wait = delay_ms / 1000.0 - (time.monotonic() - last.get(name, 0.0))
        if wait <= 0:
            last[name] = time.monotonic()
            fn()
            return
        pending.add(name)

        def later():
            pending.discard(name)
            last[name] = time.monotonic()
            try:
                fn()
            except Exception:
                # A slot exception is fatal in PyQt and aborts the process.
                return
        QTimer.singleShot(int(wait * 1000) + 1, later)

    def _text_width(self, fm, text):
        """Font-metric width of text, cached per font (the same labels repeat on every row)."""
        key = fm.height(), fm.averageCharWidth()
        cache = getattr(self, "_text_widths", None)
        if cache is None or cache[0] != key:
            cache = self._text_widths = (key, {})
        widths = cache[1]
        w = widths.get(text)
        if w is None:
            try:
                w = fm.horizontalAdvance(text)
            except AttributeError:
                w = fm.width(text)
            if len(widths) > 50000:
                widths.clear()
            widths[text] = w
        return w

    def _content_min_width(self, col):
        """Narrowest width that shows this column's longest text, from font metrics."""
        tree = self.tree
        fm = tree.fontMetrics()

        def width(text):
            return self._text_width(fm, text)

        texts = set(tree.topLevelItem(i).text(col) for i in range(tree.topLevelItemCount()))
        if col == STATUS_COL:
            texts.update(_STATUS_LABELS.values())
        widest = max([width(t) for t in texts] or [0])
        header = tree.headerItem()
        if header is not None:
            try:
                hfm = tree.header().fontMetrics()
                try:
                    head = hfm.horizontalAdvance(header.text(col))
                except AttributeError:
                    head = hfm.width(header.text(col))
            except Exception:
                head = width(header.text(col))
            widest = max(widest, head)
        # Active rows use bold text, which needs a little more room.
        if col in (0, 1, 2, STATUS_COL):
            widest = int(widest * 1.12) + 1
        # Padding for cell margins and the expand arrow come from the font and the tree.
        pad = width("MM")
        if col == 0:
            pad += tree.indentation()
        return int(widest + pad)

    def _content_minimums(self):
        tree = self.tree
        rows = tree.topLevelItemCount()
        cached = getattr(self, "_minimums_cache", None)
        now = time.monotonic()
        # One column fit asks several times; on big trees reuse the answer briefly.
        if (rows >= BIG_TREE_ROWS and cached is not None and cached[0] == rows
                and now - cached[1] < 0.25):
            return dict(cached[2])
        out = dict((col, self._content_min_width(col)) for col in range(tree.columnCount()))
        self._minimums_cache = (rows, now, out)
        return dict(out)

    def needed_width(self):
        """Dock width that shows every column at its content minimum, with tree and dock chrome."""
        floors = self._content_minimums()
        return int(sum(floors.values()) + self._tree_and_dock_chrome())

    def _style_metric(self, widget, names):
        style = widget.style()
        for name in names:
            metric = getattr(QStyle, name, None)
            if metric is None:
                pixel = getattr(QStyle, "PixelMetric", None)
                metric = getattr(pixel, name, None) if pixel is not None else None
            if metric is None:
                continue
            try:
                value = int(style.pixelMetric(metric, None, widget) or 0)
            except Exception:
                continue
            if value:
                return value
        return 0

    def _vertical_scroll_width(self, tree, needed):
        bar = tree.verticalScrollBar()
        width = 0
        if bar is not None:
            width = int(bar.sizeHint().width() or 0)
        if not width:
            from krop.wrapctrl import _scrollbar_extent
            width = _scrollbar_extent(tree)
        if needed:
            return max(0, width)
        return 0

    def _tree_needs_vscroll(self):
        tree = self.tree
        bar = tree.verticalScrollBar()
        if bar is not None:
            try:
                if bar.isVisible() and bar.maximum() > 0:
                    return True
            except Exception:
                pass
        vp = tree.viewport()
        if vp is None or vp.height() <= 0:
            return False
        height = 0
        for i in range(tree.topLevelItemCount()):
            item = tree.topLevelItem(i)
            rect = tree.visualItemRect(item)
            if rect.isValid() and rect.height() > 0:
                height += rect.height()
                continue
            hint = tree.sizeHintForRow(i)
            if hint <= 0:
                hint = item.sizeHint(0).height() if item is not None else 0
            if hint <= 0:
                hint = tree.fontMetrics().height()
            height += hint
        return height > vp.height()

    def _tree_and_dock_chrome(self):
        """Pixels around the column text: tree frame, a vertical scrollbar if needed, and dock margins."""
        tree = self.tree
        vp = tree.viewport()
        need_bar = self._tree_needs_vscroll()
        if vp is not None and tree.width() > 0 and vp.width() > 0:
            tree_chrome = tree.width() - vp.width()
            if need_bar:
                bar = tree.verticalScrollBar()
                shown = False
                if bar is not None:
                    try:
                        shown = bar.isVisible() and bar.width() > 0
                    except Exception:
                        shown = False
                if not shown:
                    tree_chrome += self._vertical_scroll_width(tree, True)
        else:
            tree_chrome = 2 * self._style_metric(tree, ("PM_DefaultFrameWidth",))
            tree_chrome += self._vertical_scroll_width(tree, need_bar)
        if self.width() > 0 and tree.width() > 0:
            dock_chrome = self.width() - tree.width()
        else:
            dock_chrome = 0
            body = self.widget()
            if body is not None:
                layout = body.layout()
                if layout is not None:
                    margins = layout.contentsMargins()
                    dock_chrome += margins.left() + margins.right()
            dock_chrome += 2 * self._style_metric(self, ("PM_DockWidgetFrameWidth", "PM_DefaultFrameWidth"))
        return max(0, int(tree_chrome)) + max(0, int(dock_chrome))

    def _widen_dock_to_columns(self):
        """Queue a dock resize. Never change dock size from inside a QDockWidget event."""
        if getattr(self, "_widen_queued", False) or getattr(self, "_widening_dock", False):
            return
        if not self.isVisible():
            return
        self._widen_queued = True
        QTimer.singleShot(0, self._apply_dock_width)

    def _apply_dock_width(self):
        self._widen_queued = False
        try:
            if getattr(self, "_widening_dock", False) or not self.isVisible():
                return
            need = self.needed_width()
            if self.width() >= need:
                return
            self._widening_dock = True
            try:
                fn = getattr(self.parent(), "widen_analysis_dock", None)
                if callable(fn):
                    fn(need)
            finally:
                self._widening_dock = False
            if getattr(self, "_fitting_columns", False):
                return
            vp = self.tree.viewport()
            self._fit_columns_to_viewport(vp.width() if vp is not None else self.tree.width())
        except Exception:
            # A slot exception is fatal in PyQt and aborts the process.
            return

    def _fit_content_columns(self):
        """Grow every column to at least the width of its longest text, and widen the dock to match."""
        self._throttled("fit", self._fit_content_columns_now)

    def _fit_content_columns_now(self):
        tree = getattr(self, "tree", None)
        if tree is None or tree.columnCount() <= STATUS_COL:
            return
        if getattr(self, "_fitting_columns", False) or getattr(self, "_widening_dock", False):
            return
        self._fitting_columns = True
        try:
            for col, need in self._content_minimums().items():
                if col != STATUS_COL and tree.columnWidth(col) < need:
                    tree.setColumnWidth(col, need)
        finally:
            self._fitting_columns = False
        viewport = tree.viewport()
        self._fit_columns_to_viewport(viewport.width() if viewport is not None else tree.width())
        self._widen_dock_to_columns()

    def _on_section_resized(self, col, _old, new):
        try:
            if getattr(self, "_fitting_columns", False) or getattr(self, "_widening_dock", False):
                return
            if not 0 <= col < self.tree.columnCount():
                return
            if new < self._content_min_width(col):
                self._fit_content_columns()
                if self.tree.columnWidth(col) < self._content_min_width(col):
                    self._fitting_columns = True
                    try:
                        self.tree.setColumnWidth(col, self._content_min_width(col))
                    finally:
                        self._fitting_columns = False
        except Exception:
            return

    def _fit_columns_to_viewport(self, view_w):
        """Keep page columns inside the panel so a child row is not beside a scrollbar.

        Leftover width goes to Status, not Label, so the Label|Target separator
        stays user-resizable. A recursive fit from the header Resize is ignored.
        """
        tree = self.tree
        if view_w < 80 or tree.columnCount() < 2:
            return
        if getattr(self, "_fitting_columns", False):
            return
        self._fitting_columns = True
        try:
            stretch = STATUS_COL
            floors = self._content_minimums()
            others = [i for i in range(tree.columnCount()) if i != stretch]
            for i in others:
                if i in floors and tree.columnWidth(i) < floors[i]:
                    tree.setColumnWidth(i, floors[i])
            used = sum(tree.columnWidth(i) for i in others)
            if used > view_w - floors[stretch]:
                scale = (view_w - floors[stretch]) / float(used)
                for i in others:
                    width = max(32, floors.get(i, 0), int(tree.columnWidth(i) * scale))
                    if tree.columnWidth(i) != width:
                        tree.setColumnWidth(i, width)
                used = sum(tree.columnWidth(i) for i in others)
            leftover = max(60, floors[stretch], int(view_w - used))
            if tree.columnWidth(stretch) != leftover:
                tree.setColumnWidth(stretch, leftover)
        finally:
            self._fitting_columns = False

    def set_running(self, name):
        self._path = name
        try:
            from krop.workpool import default_worker_count, warm_pool
            count = max(1, int(getattr(self, "_worker_count", 0) or default_worker_count()))
            path = name
            def _warm(count=count, path=path):
                try:
                    warm_pool(count, path=path)
                except Exception:
                    pass
            threading.Thread(target=_warm, name="kroppy-pool-warm-doc", daemon=True).start()
        except Exception:
            pass
        self._data = None
        self._pages = {}
        self._manual_xrefs = set()
        self._bulk_active = False
        self._bulk_status = ""
        self._reset_document_target_combo()
        self._ladder_gen = getattr(self, "_ladder_gen", 0) + 1
        self._ladder_queue = []
        self._ladder_seen = set()
        self._urgent = None
        self._finalized = False
        self._failed = False
        self._cancelled = False
        if getattr(self, "_scheduler", None) is not None:
            self._scheduler.configure(0, 0)
        self.summary.setText("Analyzing %s…" % name)
        self.preview_changed.emit()
        self._selecting = True
        try:
            self.tree.clear()
        finally:
            self._selecting = False

    def set_result(self, data):
        self._data = data
        if data and not data.get("error"):
            self._reapply_choices()
        self._selecting = True
        try:
            self._fill(data)
        finally:
            self._selecting = False
        self._select_followed()
        self.preview_changed.emit()
        self._queue_pending_ladder()

    def _queue_pending_ladder(self):
        # Prefer live per-page results. A cheap document snapshot in _data
        # must not hide pending measurements from a later full pass.
        pages = list(getattr(self, "_pages", {}).values())
        if not pages:
            data = self._data or {}
            if data.get("pages") and not data.get("error"):
                pages = data.get("pages") or []
        for page in pages:
            if not page:
                continue
            for im in page.get("images") or []:
                self._queue_ladder(im)

    def _queue_ladder(self, im):
        """Queue pending candidate measurements for this image.

        Nothing is queued while Analyze all is stopped.

        The page on screen is P1/P2; other pages wait as P3 after a short idle.
        Skipping non-focus pages left them stuck on 'measuring' with an empty queue.
        """
        if not im:
            return
        if not getattr(self, "_manual_running", False):
            return
        page_index = int(im.get("page") or 1) - 1
        queued = 0
        for cand in im.get("candidates") or []:
            if not cand.get("pending"):
                continue
            if im.get("xref") is None:
                continue
            key = ("measure", int(im.get("xref")), str(cand.get("id")))
            if self._scheduler.has_job(key):
                continue
            self._scheduler.add(key, {
                "kind": "measure", "path": self._path, "xref": int(im.get("xref")),
                "target": str(cand.get("id")), "page": page_index, "lane": "extra",
                "share": im.get("share_key") or "", "stored": int(im.get("bytes") or 0),
                "filt": im.get("filter_name") or "", "gen": self._ladder_gen,
            })
            _log_job("queued", {"kind": "measure", "page": page_index,
                                "xref": im.get("xref"), "target": cand.get("id")})
            queued += 1
        if queued:
            self._wake.set()

    def prioritize(self, xref, target_id, token=None):
        """The chosen target is P0 until it is measured and previewed."""
        if target_id == "keep":
            self._scheduler.set_urgent(None, None)
            self._wake.set()
            return
        self._urgent = (int(xref), str(target_id), token)
        self._scheduler.set_urgent(xref, target_id)
        im = self._find_image(xref) or {
            "xref": xref, "page": self._follow_page or 1, "bytes": 0,
            "filter_name": "", "share_key": "",
        }
        page_index = int(im.get("page") or (self._follow_page or 1)) - 1
        cand = None
        for item in im.get("candidates") or []:
            if item.get("id") == target_id:
                cand = item
                break
        if cand is None or cand.get("pending") or cand.get("est_bytes") is None:
            self._start_p0({
                "kind": "measure", "path": self._path, "xref": int(xref),
                "target": str(target_id), "page": page_index, "lane": "choice",
                "share": im.get("share_key") or "", "stored": int(im.get("bytes") or 0),
                "filt": im.get("filter_name") or "", "gen": self._ladder_gen, "token": token,
            })
        self._wake.set()
        self._refresh_progress()

    def _preview_already_running(self, xref, target, rotation):
        xref, target, rotation = int(xref), str(target), int(rotation or 0)
        for job in getattr(self, "_p0_jobs", []) or []:
            p = getattr(job, "payload", None) or {}
            if (p.get("kind") == "preview" and int(p.get("xref") or 0) == xref
                    and str(p.get("target")) == target):
                return True
        sched = getattr(self, "_scheduler", None)
        if sched is not None and sched.has_job(("preview", xref, target, rotation)):
            return True
        if ("preview", xref, target, rotation) in (getattr(self, "_delayed_previews", None) or {}):
            return True
        return False

    # Automatic previews wait this long, so quickly flipping through pages
    # does not start work for pages that are left straight away.
    _preview_delay_ms = 200

    def _drop_offscreen_previews(self, focus):
        sched = getattr(self, "_scheduler", None)
        if sched is not None and hasattr(sched, "drop_queued_previews"):
            sched.drop_queued_previews(keep_page=int(focus))
        pending = getattr(self, "_delayed_previews", None) or {}
        for key in [k for k, pl in pending.items() if int(pl.get("page") or 0) != int(focus)]:
            pending.pop(key, None)

    def _start_delayed_previews(self):
        pending = getattr(self, "_delayed_previews", None) or {}
        self._delayed_previews = {}
        focus = int(getattr(self._scheduler, "focus", 0) or 0)
        for key, payload in pending.items():
            if int(payload.get("page") or 0) != focus:
                continue
            self._scheduler.add(key, payload)
        self._wake.set()

    def enqueue_preview(self, path, xref, target, rotation, token, priority):
        # A crop change or page turn does not change the source stream. Reuse
        # a cached encoding for this (path, xref, target) with no re-encode.
        import time
        from krop.activitylog import log_preview
        t0 = time.perf_counter()
        im = self._find_image(xref)
        if im is not None:
            page = int(im.get("page") or 1)
        else:
            page = int(self._follow_page or 1)
        try:
            from krop.pdfimage import cached_encoded
            enc = cached_encoded(path, xref, target)
        except Exception:
            enc = None
        if enc and enc.get("data"):
            viewer = getattr(self.parent(), "viewer", None)
            ok = False
            reason = "no viewer"
            if viewer is not None:
                ok = bool(viewer.install_preview(
                    path, int(xref), target, enc, token,
                    int(rotation or 0), rendered=None))
                reason = getattr(viewer, "_preview_refusal", None)
            ms = (time.perf_counter() - t0) * 1000.0
            log_preview("cache hit", page, xref, target, ms, "reused (no re-encode)")
            if not ok:
                log_preview("skip", page, xref, target, ms, reason or "not drawn")
            if ok:
                watch = getattr(self, "_watch", None)
                if watch and watch[2] == token:
                    self._preview_timer.stop()
            return
        if self._preview_already_running(xref, target, rotation):
            ms = (time.perf_counter() - t0) * 1000.0
            log_preview("skip", page, xref, target, ms, "already in flight")
            return
        im = self._find_image(xref)
        if im is not None:
            page_index = int(im.get("page") or 1) - 1
        else:
            page_index = (self._follow_page or 1) - 1
        payload = {
            "kind": "preview", "path": path, "xref": int(xref), "target": str(target),
            "rotation": int(rotation or 0), "token": token, "page": page_index,
            "lane": "choice" if priority <= 0 else "page", "gen": self._ladder_gen,
            "max_edge": self._preview_edge(xref),
        }
        if priority <= 0:
            # The chosen preview runs on its own thread, not behind the ladder.
            self._start_p0(payload)
            self._arm_preview_watch(int(xref), str(target), token)
            return
        key = ("preview", int(xref), str(target), int(rotation or 0))
        delay = int(getattr(self, "_preview_delay_ms", 0) or 0)
        if delay <= 0:
            self._scheduler.add(key, payload)
            self._wake.set()
            return
        if not hasattr(self, "_delayed_previews"):
            self._delayed_previews = {}
            self._preview_delay_timer = QTimer(self)
            self._preview_delay_timer.setSingleShot(True)
            self._preview_delay_timer.timeout.connect(self._start_delayed_previews)
        self._delayed_previews[key] = payload
        self._preview_delay_timer.start(delay)

    def _preview_edge(self, xref):
        """On-screen pixels of this image at the current zoom. None means full resolution."""
        import math
        viewer = getattr(self.parent(), "viewer", None)
        if viewer is None:
            return None
        try:
            rects = viewer.imagePlacementRects(int(xref))
        except Exception:
            return None
        edge = 0.0
        for rect in rects or []:
            edge = max(edge, float(rect[2]), float(rect[3]))
        if edge <= 0:
            return None
        scale = 1.0
        scene = viewer.scene() if hasattr(viewer, "scene") else None
        if scene is not None:
            for view in scene.views():
                tr = view.transform()
                scale = max(scale, abs(tr.m11()), abs(tr.m22()))
        return max(1, int(math.ceil(edge * scale)))

    def _start_p0(self, payload):
        job = _P0Job(payload)
        job.done.connect(self._on_p0)
        self._p0_jobs.append(job)
        job.finished.connect(lambda done=job: self._p0_jobs.remove(done) if done in self._p0_jobs else None)
        job.start()

    def _arm_preview_watch(self, xref, target, token):
        self._watch = (int(xref), str(target), token)
        self._preview_timer.start(int(self._preview_timeout_ms))

    def _on_preview_timeout(self):
        watch = getattr(self, "_watch", None)
        if not watch:
            return
        xref, target, token = watch
        viewer = getattr(self.parent(), "viewer", None)
        if viewer is None or not viewer.busyVisible() or viewer._busy_token != token:
            return
        self._close_preview(xref, token)
        self._mark_target_note(
            xref, target, "preview timed out",
            "Preview did not finish within %d seconds." % (int(self._preview_timeout_ms) // 1000))
        self._log_p0("preview xref %s %s: timed out" % (xref, str(target).replace("-", "")), None)

    def job_order(self):
        return list(self._scheduler.order())

    def urgent(self):
        return self._urgent

    def yield_to_urgent(self):
        """Kept for callers. Page jobs now yield on their own between images."""
        import time
        deadline = time.time() + 20
        while time.time() < deadline and self._scheduler.has_priority(0):
            self._wake.set()
            time.sleep(0.02)

    def _others_still_working(self):
        """True if some other page still needs a full scan or measurements."""
        sched = self._scheduler
        focus = sched.focus
        for index in range(sched.page_count):
            if index == focus:
                continue
            mode = sched.scanned.get(index)
            if mode == "error":
                continue
            if mode != "full":
                return True
            rec = (self._pages or {}).get(index + 1)
            if not self._page_is_complete(rec):
                return True
        return False

    def _submit_available(self):
        if not self._path or getattr(self, "_scheduler", None) is None:
            return
        if not getattr(self, "_manual_running", False):
            # Page scans run only while Analyze all is running.
            return
        if self._scheduler.page_count <= 0:
            return
        claimed_any = False
        limit = max(1, int(getattr(self._scheduler, "workers", 1) or 1) * 2)
        for _ in range(limit):
            claimed = self._scheduler.claim_next_page(self._path, self.error_threshold(), self._ladder_gen)
            if not claimed:
                break
            claimed_any = True
            job = self._scheduler.jobs.get(claimed) or {}
            _log_job("queued", job or {"kind": "page", "page": claimed[1] if claimed else None,
                                       "cheap": job.get("cheap")})
            self._wake.set()
            self._last_sched_reason = None
        if not claimed_any:
            reason = self._scheduler.explain_next()
            if reason and reason != getattr(self, "_last_sched_reason", None):
                self._last_sched_reason = reason
                try:
                    from krop.activitylog import is_verbose, log
                    if is_verbose():
                        log("ANALYZE", "scheduler %s" % reason)
                except Exception:
                    pass
        self._refresh_progress()

    def _active_work_text(self):
        """Every in-flight job, e.g. 'measuring p7, p8, p9 · first pass p10'."""
        sched = getattr(self, "_scheduler", None)
        items = list(sched.active_work()) if sched is not None else []
        for job in list(getattr(self, "_p0_jobs", None) or []):
            payload = getattr(job, "payload", None) or {}
            items.append((_job_activity(payload), payload.get("page")))
        return format_active_work(items)

    def _refresh_progress(self):
        self._settle_choices()
        self._refresh_page_status()
        self._update_manual_button()
        if getattr(self, "_scheduler", None) is None or self._scheduler.page_count <= 0:
            return
        page = self._follow_page or (self._scheduler.focus + 1)
        rec = (self._pages or {}).get(page)
        images = (rec or {}).get("images") or []
        ready = sum(1 for im in images if im.get("target"))
        work = self._active_work_text()
        if work:
            other = work
        elif not self._scheduler.background:
            other = "off"
        elif self._others_still_working():
            other = "idle"
        else:
            other = "done"
        if rec is not None and not images:
            line = "page %d: No images on this page — nothing to reduce; other pages: %s" % (page, other)
        else:
            line = "page %d: %d/%d images ready; %s: %s" % (
                page, ready, len(images), "working" if work else "other pages", other)
        if getattr(self, "_finalized", False) or getattr(self, "_failed", False):
            return
        self.summary.setText(line)
        self._maybe_final()

    def _maybe_final(self):
        if getattr(self, "_finalized", False) or getattr(self, "_failed", False):
            return
        if not self._scheduler.all_visited():
            return
        pages = []
        images = []
        for index in range(self._scheduler.page_count):
            rec = (self._pages or {}).get(index + 1)
            if rec is None:
                return
            mode = self._scheduler.scanned.get(index)
            if mode != "error" and not self._page_is_complete(rec):
                return
            pages.append(rec)
            images.extend(rec.get("images") or [])
        if not getattr(self, "_analysis_logged_total", True):
            self._analysis_logged_total = True
            try:
                import time as _time
                from krop.activitylog import log
                log("ANALYZE", "analysis done pages=%d images=%d wall=%.1fs" % (
                    len(pages), len(images), _time.monotonic() - float(self._analysis_t0)))
            except Exception:
                pass
        try:
            from krop.analyze import _document, analyze_lines
            from krop.activitylog import log
            summary = _document(pages, images)
        except Exception:
            return
        self._data = {"summary": summary, "pages": pages, "images": images}
        self._finalized = True
        if getattr(self, "_manual_running", False) and self._colors_pending():
            # Pages are analyzed, but the color checks are not done yet.
            win = self._color_win()
            try:
                from krop.textgroups import analysis_color_ensure
                analysis_color_ensure(win)
            except Exception:
                pass
            if self._colors_pending():
                self._color_wait = True
                self._show_summary(summary)
                self._update_manual_button()
                return
        self._color_wait = False
        self._manual_running = False
        self._manual_done = True
        self._update_manual_button()
        self._show_summary(summary)
        try:
            for line in analyze_lines(self._data):
                log("ANALYZE", line)
        except Exception:
            pass

    def _show_worker_error(self, exc):
        import traceback
        self._failed = True
        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        message = None
        try:
            from krop.analyze import missing_message
            message = missing_message(exc)
        except Exception:
            message = None
        if not message:
            message = "Analysis failed: %s" % exc
        self.summary.setText(message)
        self._refresh_page_status()
        try:
            from krop.activitylog import log
            log("ANALYZE", "failed: %s" % message)
            for line in tb.splitlines():
                log("ANALYZE", line)
        except Exception:
            pass

    def _on_work(self, message):
        delivery = message.get("_delivery")
        if delivery is not None and getattr(self, "_scheduler", None) is not None:
            self._scheduler.take_delivery(delivery)
        payload = message.get("payload") or {}
        if payload.get("gen") not in (None, self._ladder_gen):
            # A bumped generation must not leave the page stuck in queued_pages.
            if payload.get("kind") == "page":
                self._scheduler.note_not_queued(payload.get("page"))
            self._scheduler.note_finished(payload.get("_key"))
            _log_job("cancelled", payload, note="stale generation",
                     elapsed=message.get("elapsed"), error=message.get("error"))
            self._submit_available()
            return
        kind = payload.get("kind")
        if message.get("error") is not None:
            if kind == "cleanup":
                self.cleanup_job_finished.emit(
                    payload, None, message.get("error"))
                self._refresh_progress()
                self._submit_available()
                return
            if kind in ("measure", "preview"):
                short = str(message.get("error")).strip().splitlines()[0]
                self._mark_target_note(
                    payload.get("xref"), payload.get("target"),
                    "failed: " + short, str(message.get("error")))
                self._log_p0("failed %s xref %s %s: %s" % (
                    kind, payload.get("xref"), payload.get("target"), short),
                    message.get("error"))
                self._refresh_progress()
                self._submit_available()
                return
            self._show_worker_error(message.get("error"))
            if kind == "page":
                self._scheduler.mark_scanned(payload.get("page"), "error")
            return
        if kind == "page":
            rec = message.get("result")
            index = payload.get("page")
            if rec:
                mode = "cheap" if payload.get("cheap") else "full"
                if mode == "full":
                    _log_skipped_heavy(rec, self)
                already = (self._pages or {}).get(int(index) + 1) if hasattr(self, "_pages") else None
                if mode == "cheap" and (
                        (already and already.get("scan") == "full")
                        or self._scheduler.scanned.get(int(index)) == "full"):
                    self._scheduler.note_not_queued(index)
                else:
                    self._scheduler.mark_scanned(index, mode)
                    self.add_page(rec)
                    if mode == "full":
                        for im in rec.get("images") or []:
                            self._queue_ladder(im)
            else:
                self._scheduler.note_not_queued(index)
            self._refresh_progress()
            self._submit_available()
            self.preview_changed.emit()
            return
        if kind == "measure":
            self._apply_measure(payload, message.get("result"))
            self._refresh_progress()
            self._submit_available()
        elif kind == "cleanup":
            self.cleanup_job_finished.emit(
                payload, message.get("result"), message.get("error"))
            self._refresh_progress()
            self._submit_available()
        elif kind == "preview":
            self._finish_preview(payload, message.get("result"), message.get("error"), message.get("elapsed"))

    def _on_p0(self, message):
        payload = message.get("payload") or {}
        if payload.get("gen") not in (None, self._ladder_gen):
            return
        kind = payload.get("kind")
        elapsed = message.get("elapsed")
        label = "on-demand %s p%s xref %s %s worker=chosen-thread: %.0f ms (%.1f s)" % (
            kind, int(payload.get("page") or 0) + 1, payload.get("xref"),
            str(payload.get("target")).replace("-", ""),
            float(elapsed or 0) * 1000.0, float(elapsed or 0))
        self._log_p0(label, message.get("error"))
        stages = ""
        result = message.get("result")
        if isinstance(result, dict):
            stages = result.get("stages") or ""
        if not stages and kind == "measure":
            try:
                from krop.desky import stages_format
                from krop.pdfimage import cached_stages
                stages = stages_format(cached_stages(
                    payload.get("path"), payload.get("xref"), payload.get("target")))
            except Exception:
                stages = ""
        if stages:
            self._log_p0("stages xref %s %s: %s" % (
                payload.get("xref"), str(payload.get("target")).replace("-", ""), stages), None)
        if kind == "measure":
            if message.get("error") is not None or message.get("result") is None:
                self._fail_p0(payload, message.get("error") or RuntimeError("measurement returned nothing"))
                return
            self._apply_measure(payload, message.get("result"))
            self._refresh_progress()
            return
        self._finish_preview(payload, message.get("result"), message.get("error"), elapsed)

    def _finish_preview(self, payload, result, error, elapsed):
        xref = payload.get("xref")
        target = str(payload.get("target"))
        token = payload.get("token")
        watch = getattr(self, "_watch", None)
        if watch and token is not None and watch[2] != token:
            return
        if error is not None or result is None:
            self._fail_p0(payload, error or RuntimeError("preview returned nothing"))
            return
        viewer = getattr(self.parent(), "viewer", None)
        try:
            if isinstance(result, dict) and result.get("entry"):
                self._apply_measure(payload, result["entry"])
            if isinstance(result, dict) and result.get("encoded"):
                ok = viewer is not None and viewer.install_preview(
                    payload.get("path"), int(xref), target, result["encoded"], token,
                    int(payload.get("rotation") or 0), rendered=result.get("rendered"))
                reason = getattr(viewer, "_preview_refusal", None) if viewer is not None else "no viewer"
                if not ok and reason == "not-applied":
                    # Retry once: the working copy may have been rebuilt mid-install.
                    ok = viewer.install_preview(
                        payload.get("path"), int(xref), target, result["encoded"], token,
                        int(payload.get("rotation") or 0), rendered=result.get("rendered"))
                    reason = getattr(viewer, "_preview_refusal", None)
                    self._log_p0("preview xref %s %s retried once: %s" % (
                        xref, target.replace("-", ""), "drawn" if ok else "still not drawn"), None)
                if not ok and reason in ("superseded", "not-on-page"):
                    # Not an error: the page changed, or a different target was picked.
                    why = ("target changed" if reason == "superseded"
                           else "page no longer shown")
                    self._log_p0("preview xref %s %s kept, not drawn: %s (stream cached)" % (
                        xref, target.replace("-", ""), why), None)
                    self._close_preview(xref, token)
                    if watch and watch[2] == token:
                        self._preview_timer.stop()
                    return
                if not ok:
                    raise RuntimeError("preview was not drawn (%s)" % (reason or "unknown"))
            elif isinstance(result, dict):
                # A measurement dict is not pixels. Never hand it to the image converter.
                note = (result.get("entry") or {}).get("note") or "preview produced no image stream"
                raise RuntimeError(note)
            elif viewer is None or not viewer.deliverPreview({
                    "xref": xref, "target": target,
                    "rotation": payload.get("rotation") or 0, "token": token, "rgba": result}):
                raise RuntimeError("preview was not drawn")
        except Exception as exc:
            self._fail_p0(payload, exc)
            return
        if watch and watch[2] == token:
            self._preview_timer.stop()

    def _fail_p0(self, payload, exc):
        """A chosen preview or measurement failed. Drop the spinner and say why."""
        import traceback
        xref = payload.get("xref")
        target = str(payload.get("target"))
        token = payload.get("token")
        self._close_preview(xref, token)
        watch = getattr(self, "_watch", None)
        if watch and token is not None and watch[2] == token:
            self._preview_timer.stop()
        short = str(exc).strip().splitlines()[0] if exc else "unknown"
        if len(short) > 80:
            short = short[:77] + "..."
        detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)) if exc else short
        if short.startswith("refused"):
            self._mark_target_note(xref, target, short, detail)
        else:
            self._mark_target_note(xref, target, "failed: " + short, detail)
        self._log_p0("failed %s xref %s %s: %s" % (payload.get("kind"), xref, target, short), exc)
        # A failed preview must not hold the queue: drop the urgent claim on
        # it, then let the scheduler and page status carry on.
        try:
            if self._urgent and self._urgent[0] == xref and self._urgent[1] == target:
                self._urgent = None
                self._scheduler.set_urgent(None, None)
            self._wake.set()
            self._refresh_progress()
            self._submit_available()
        except Exception:
            pass

    def _settle_choices(self):
        """Apply the intended target once every candidate of an image is measured.

        A page is complete only when its chosen target equals the intended one.
        If the final measurement came through a path that did not apply it (a
        failed preview, a placeholder keep), nothing else would, and the page
        would show its hourglass forever and block the final summary.
        """
        holder = self._holder()
        pages = holder.get("pages") or []
        if not pages:
            return
        from krop.analyze import apply_chosen_target
        seen = set()
        changed = False
        for page in pages:
            if not page or page.get("scan") != "full":
                continue
            for im in page.get("images") or []:
                xref = im.get("xref")
                if xref is None:
                    continue
                key = im.get("share_key") or str(xref)
                if key in seen:
                    continue
                cands = im.get("candidates") or []
                if not cands or any(c.get("pending") for c in cands):
                    continue
                intended = self._intended_choice(im)
                chosen = im.get("chosen_target") or im.get("target")
                if not intended or intended == chosen:
                    continue
                cand = None
                for item in cands:
                    if item.get("id") == intended:
                        cand = item
                        break
                if cand is None:
                    continue
                seen.add(key)
                fields = dict(cand)
                cached = self._encoded.get((key, intended))
                if cached:
                    fields.update(cached)
                fields["id"] = intended
                if intended == "keep":
                    fields.setdefault("error_mae", 0)
                    fields.setdefault("error_max", 0)
                elif fields.get("est_bytes") is None:
                    continue
                apply_chosen_target(holder, xref, fields)
                if not self._choices.get(key) or xref not in self._manual_xrefs:
                    self._choices.pop(key, None)
                    self._choices.pop(str(xref), None)
                for other in pages:
                    for twin in (other or {}).get("images") or []:
                        if twin.get("xref") == xref or (twin.get("share_key") or None) == (im.get("share_key") or object()):
                            if xref not in self._manual_xrefs:
                                twin["recommended_target"] = intended
                changed = True
        if changed:
            self._refresh_after_choice()

    def _close_preview(self, xref, token):
        viewer = getattr(self.parent(), "viewer", None)
        if viewer is None:
            return
        if viewer._busy_token is not None and token is not None and viewer._busy_token != token:
            return
        viewer.clearBusy()
        tokens = getattr(viewer, "_preview_tokens", None)
        if tokens is not None and xref is not None:
            tokens[int(xref)] = (token, "closed")

    def _mark_target_note(self, xref, target, note, detail):
        _holder, matches = self._matching_images(xref, "")
        if not matches:
            im = self._find_image(xref)
            matches = [im] if im else []
        for im in matches:
            if im is None:
                continue
            for cand in im.get("candidates") or []:
                if str(cand.get("id")) == str(target):
                    cand["note"] = note
                    cand["note_detail"] = detail
                    cand["pending"] = False
            page_no = im.get("page")
            row = self._row_for_page(page_no) if page_no else None
            if row is not None:
                self._refresh_image_texts(row, im)

    def _log_p0(self, line, exc):
        import sys
        import traceback
        sys.stderr.write(line + "\n")
        try:
            from krop.activitylog import log
            log("ANALYZE", line)
            if exc is not None:
                tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
                sys.stderr.write(tb)
                if not tb.endswith("\n"):
                    sys.stderr.write("\n")
                for row in tb.splitlines():
                    log("ANALYZE", row)
        except Exception:
            pass

    def _matching_images(self, xref, share):
        holder = self._holder()
        matches = []
        for page in holder.get("pages") or []:
            if not page:
                continue
            for im in page.get("images") or []:
                if im.get("xref") == xref or (share and im.get("share_key") == share):
                    matches.append(im)
        for im in holder.get("images") or []:
            if im.get("xref") == xref or (share and im.get("share_key") == share):
                matches.append(im)
        return holder, matches

    def _apply_measure(self, payload, result):
        if not result:
            return
        xref = payload.get("xref")
        target = str(payload.get("target"))
        share = payload.get("share") or ""
        holder, matches = self._matching_images(xref, share)
        if not matches:
            return
        limit = float(self.error_threshold())
        mae = result.get("error_mae")
        p995 = result.get("error_p995")
        from krop.imagetarget import candidate_is_over
        over = candidate_is_over(
            target, mae, p995, limit, near_binary=result.get("near_binary"))
        fields = dict(result)
        fields["id"] = target
        fields["over"] = over
        fields["pending"] = False
        fields["unmeasured"] = False
        if over:
            try:
                from krop.activitylog import log
                log("ANALYZE", "over limit p%s xref %s %s: mae %s p99.5 %s limit=%s%s" % (
                    int(payload.get("page") or 0) + 1, xref, target,
                    mae, p995, limit,
                    "; still applied (chosen for all images)"
                    if self.document_target() not in ("recommended", "keep", None, "")
                    else "; not applied, falling back"))
            except Exception:
                pass
        if result.get("near_binary") is not None:
            fields["near_binary"] = result.get("near_binary")
        for im in matches:
            for cand in im.get("candidates") or []:
                if cand.get("id") == target:
                    cand.update(fields)
                    cand["pending"] = False
                    cand["unmeasured"] = False
        if xref is not None:
            self._reconcile_document_target(xref)
        chosen = self._choices.get(share) or self._choices.get(str(xref))
        if chosen == target:
            from krop.analyze import apply_chosen_target
            from krop.pdfimage import arm_save, cached_encoded
            apply_chosen_target(holder, xref, fields)
            enc = cached_encoded(payload.get("path"), xref, target)
            if enc:
                arm_save(enc.get("source_sha"), enc)
        else:
            user_picked = bool(chosen)
            pending_left = any(c.get("pending") or c.get("unmeasured")
                               for im in matches for c in (im.get("candidates") or []))
            if not user_picked and not pending_left:
                from krop.imagetarget import choose_smallest
                from krop.analyze import apply_chosen_target
                best = choose_smallest(matches[0].get("candidates") or [], matches[0].get("bytes") or 0)
                rec_id = best.get("id") if best else "keep"
                for im in matches:
                    im["recommended_target"] = rec_id
                if best and best.get("id") != matches[0].get("target"):
                    apply_chosen_target(holder, xref, best)
        self._refresh_after_choice()
        if getattr(self, "_bulk_active", False):
            self._update_bulk_status()
            # After each image (and when the last one finishes), show the
            # cached preview of the page on screen if its target is set.
            self.preview_changed.emit()

    def _holder(self):
        data = self._data or {}
        if data.get("pages") and not data.get("error"):
            return data
        return {"pages": list(getattr(self, "_pages", {}).values()), "images": [], "summary": None}

    def preview_enabled(self):
        return bool(self.previewBox.isChecked())

    def preview_plan(self, page_no):
        """Images on this 1-based page whose chosen target is not keep."""
        if not self.preview_enabled():
            return []
        try:
            page_no = int(page_no)
        except (TypeError, ValueError):
            return []
        plan = []
        seen = set()
        pages = []
        data = self._data or {}
        if data.get("pages") and not data.get("error"):
            pages = data.get("pages") or []
        else:
            pages = list(getattr(self, "_pages", {}).values())
        for page in pages:
            if not page or page.get("page") != page_no:
                continue
            for im in page.get("images") or []:
                xref = im.get("xref")
                if xref in seen:
                    continue
                share = im.get("share_key") or ""
                chosen = self._choices.get(share) or self._choices.get(str(xref))
                chosen = chosen or im.get("chosen_target") or im.get("target")
                if not chosen or chosen == "keep":
                    continue
                seen.add(xref)
                plan.append({"xref": xref, "target": str(chosen)})
        return plan

    def save_target_plan(self):
        """Every image's intended save target, in page and image order.

        Includes keep (so Save can log the skip) and marks targets that were
        still pending, so they can be encoded at save time instead of skipped.
        """
        pages = []
        data = self._data or {}
        if data.get("pages") and not data.get("error"):
            pages = data.get("pages") or []
        else:
            pages = list(getattr(self, "_pages", {}).values())
        plan = []
        for page in pages:
            if not page:
                continue
            try:
                page_no = int(page.get("page") or 0)
            except (TypeError, ValueError):
                continue
            for index, im in enumerate(page.get("images") or []):
                target, pending = self._save_choice(im)
                plan.append({
                    "page": page_no,
                    "index": index,
                    "xref": im.get("xref"),
                    "path": getattr(self, "_path", None),
                    "target": str(target or "keep"),
                    "pending": bool(pending),
                })
        return plan

    def _save_choice(self, im):
        """Target to write on Save, and whether it was still pending."""
        pending = any(c.get("pending") for c in (im or {}).get("candidates") or [])
        intended = self._intended_choice(im)
        if intended and intended != "keep":
            return intended, pending
        if pending:
            from krop.imagetarget import choose_smallest
            best = choose_smallest((im or {}).get("candidates") or [], (im or {}).get("bytes") or 0)
            if best and best.get("id") and best.get("id") != "keep":
                return best["id"], True
        return intended or "keep", pending

    def _fill(self, data):
        if not data:
            self.summary.setText("Analysis cancelled.")
            self.cancel_pending()
            return
        self.tree.clear()
        if data.get("error"):
            message = data.get("message")
            if not message:
                last = data["error"].strip().splitlines()[-1]
                message = "Analysis failed: %s" % last
            self.summary.setText(message)
            for line in data["error"].splitlines()[-12:]:
                self.tree.addTopLevelItem(QTreeWidgetItem(["", "", "", line, ""]))
            return
        self._show_summary(data["summary"])
        for page in data["pages"]:
            if not page:
                continue
            row = QTreeWidgetItem(["", "", "", "", "", "", ""])
            row.setData(0, _USER, page["page"])
            self._fill_row(row, page)
            self.tree.addTopLevelItem(row)
        self.tree.expandAll()

    def _show_summary(self, summary):
        s = summary or {}
        bpp = "" if s.get("suggested_bpp") is None else ", %s bpp" % s["suggested_bpp"]
        pct = s.get("savings_pct")
        if pct is None:
            pct_s = ""
        elif pct > 0.5:
            pct_s = ", %.0f%% smaller" % pct
        else:
            pct_s = ""
        text = (
            "Document: %s → %s%s. %d page(s), %d image(s), %d duplicate(s), %d blocker(s). %s → %s%s."
            % (s.get("label"), s.get("target"), bpp, s.get("pages") or 0, s.get("images") or 0,
               s.get("duplicates") or 0, s.get("blocker_count") or 0,
               _fmt_bytes(s.get("image_bytes")), _fmt_bytes(s.get("est_bytes")), pct_s))
        empty = int(s.get("pages_without_images") or 0)
        if empty:
            numbers = s.get("pages_without_images_list") or []
            listed = ", ".join(str(n) for n in numbers[:12])
            if len(numbers) > 12:
                listed += ", …"
            if listed:
                text += " %d page(s) with no images: %s." % (empty, listed)
            else:
                text += " %d page(s) with no images." % empty
        extra = getattr(self, "_bulk_status", "") or ""
        if extra:
            text += " " + extra
        self.summary.setText(text)

    def error_threshold(self):
        return float(self.errorBox.value())

    def _emit_threshold(self):
        value = float(self.errorBox.value())
        QSettings().setValue("Analysis/ErrorThreshold", str(value))
        self.threshold_changed.emit(value)

    def begin(self, count):
        """Show one pending row per page. Filled in as each page finishes."""
        self._manual_started = True
        self._manual_running = True
        self._cancelled = False
        self._failed = False
        self._finalized = False
        self._selecting = True
        self._arrived = 0
        self._total = int(count)
        self._pages = {}
        import time as _time
        self._analysis_t0 = _time.monotonic()
        self._analysis_logged_total = False
        try:
            from krop.activitylog import log
            from krop.workpool import default_worker_count
            workers = int(getattr(self, "_worker_count", 0) or default_worker_count())
            log("ANALYZE", "analysis start pages=%d workers=%d (page scans in a %d-process pool; measures on %d threads)" % (
                int(count), workers, workers, workers))
        except Exception:
            pass
        try:
            self.tree.clear()
            self.summary.setText("Analyzing… 0/%d" % count)
            # One batch insert with repaints off: per-row inserts were the slow part.
            rows = []
            index = {}
            for number in range(1, int(count) + 1):
                row = QTreeWidgetItem([str(number), "", "", "", "", "", ""])
                row.setData(0, _USER, number)
                self._set_page_status(row, "queued")
                rows.append(row)
                index[number] = row
            self.tree.setUpdatesEnabled(False)
            try:
                self.tree.addTopLevelItems(rows)
            finally:
                self.tree.setUpdatesEnabled(True)
            self._row_index = index
        finally:
            self._selecting = False
        self._fit_content_columns()
        self._select_followed()
        if getattr(self, "_scheduler", None) is not None:
            focus = (self._follow_page or 1) - 1
            self._scheduler.configure(int(count), focus)
            self._scheduler.set_analyze_all(True)
            if self._path:
                self._submit_available()
        self._update_manual_button()

    def show_shared_image(self, im):
        """Attach an already-analyzed shared image to every page that uses it."""
        if not im:
            return
        pages = im.get("pages") or []
        if not pages and im.get("page"):
            pages = [im.get("page")]
        self._selecting = True
        try:
            for number in pages:
                row = self._row_for_page(number)
                if row is None:
                    continue
                self._upsert_image(row, im, number)
        finally:
            self._selecting = False

    def _upsert_image(self, row, im, page_no):
        xref = im.get("xref")
        for i in range(row.childCount()):
            child = row.child(i)
            if child.data(0, _XREF) == xref:
                self._paint_image(child, im)
                return
        child = QTreeWidgetItem(["", "", "", "", "", ""])
        child.setData(0, _USER, page_no)
        child.setData(0, _XREF, xref)
        child.setData(0, _PAGES, _page_list(im.get("pages"), page_no))
        self._paint_image(child, im)
        row.insertChild(0, child)
        self._install_combo(child, im)

    def _paint_image(self, child, im):
        child.setText(1, im.get("detail") or "")
        child.setText(3, im.get("target_text") or "")
        tip = im.get("link_tip") or ""
        if tip:
            child.setToolTip(1, tip)
        host = self.tree.itemWidget(child, 0)
        if host is not None:
            label = host.findChild(QLabel, "imageDetail")
            if label is not None:
                label.setText(im.get("detail") or "")
                label.setToolTip(tip or im.get("detail") or "")

    def add_page(self, page):
        if not page:
            return
        if not hasattr(self, "_pages"):
            self._pages = {}
        already = self._pages.get(page["page"])
        if already and already.get("scan") == "full" and page.get("scan") == "cheap":
            return
        self._pages[page["page"]] = page
        self._selecting = True
        try:
            row = self._row_for_page(page["page"])
            if row is None:
                row = QTreeWidgetItem(["", "", "", "", "", "", ""])
                row.setData(0, _USER, page["page"])
                self._fill_row_texts(row, page)   # before insert: no view updates
                self.tree.addTopLevelItem(row)
            self._fill_row(row, page)
            self._arrived = getattr(self, "_arrived", 0) + 1
        finally:
            self._selecting = False
        # Following scrolls the tree, which forces a full relayout of every row.
        self._throttled("follow", self._select_followed)
        self.preview_changed.emit()
        for im in page.get("images") or []:
            self._queue_ladder(im)
            if im.get("xref") is not None:
                self._reconcile_document_target(im.get("xref"))
        self._refresh_progress()
        self._update_bulk_status()

    def _fill_row_texts(self, row, page):
        """Page row cells. Unchanged cells are not set again: on a tree with
        thousands of rows every setText costs QTreeView an O(rows) lookup."""
        images = page.get("images") or []
        count = page.get("image_count")
        if count is None:
            count = len(images)
        # Cheap first pass only knows the stored colorspace. Leave the page
        # label and Target blank until a full analysis has actually chosen them.
        cheap = page.get("scan") == "cheap"
        cells = [
            str(page["page"]),
            "" if cheap else (page.get("label") or ""),
            "" if cheap else (page.get("target") or ""),
            str(count),
            str(page.get("blocker_count") or 0),
            _size_text(page.get("image_bytes"), page.get("image_est"), page.get("savings_pct")),
        ]
        for col, text in enumerate(cells):
            if row.text(col) != text:
                row.setText(col, text)
        tip = "" if cheap else _page_target_tip(page)
        if row.toolTip(2) != tip:
            row.setToolTip(2, tip)

    def _fill_row(self, row, page):
        images = page.get("images") or []
        self._fill_row_texts(row, page)
        # Build the child rows detached and insert them in one call: each
        # insert into a big tree costs the view a relayout.
        children = []
        hosts = []
        for im in images:
            child = QTreeWidgetItem(["", "", "", "", "", ""])
            child.setData(0, _USER, page["page"])
            child.setData(0, _XREF, im.get("xref"))
            child.setData(0, _PAGES, _page_list(im.get("pages"), page["page"]))
            self._paint_image(child, im)
            children.append(child)
            hosts.append((child, None, im))
        if not images:
            from krop.analyze import NO_IMAGES_NOTE
            child = QTreeWidgetItem(["", NO_IMAGES_NOTE, "", "", "", "", ""])
            child.setData(0, _USER, page["page"])
            children.append(child)
            hosts.append((child, NO_IMAGES_NOTE, None))
        for blocker in page.get("blockers") or []:
            child = QTreeWidgetItem(["", blocker["text"], "", "", "", "", ""])
            child.setData(0, _USER, page["page"])
            xref = _blocker_xref(blocker)
            if xref:
                child.setData(0, _XREF, xref)
                child.setData(0, _PAGES, _page_list(None, page["page"]))
            children.append(child)
            hosts.append((child, blocker["text"], None))
        for note in page.get("notes") or []:
            child = QTreeWidgetItem(["", note, "", "", "", "", ""])
            child.setData(0, _USER, page["page"])
            children.append(child)
            hosts.append((child, note, None))
        if row.childCount():
            row.takeChildren()
        if children:
            row.addChildren(children)
        for child, text, im in hosts:
            if im is not None:
                self._install_combo(child, im)
            else:
                self._host_child_row(child, text)
        if not images:
            row.setExpanded(True)
        # Status is filled in by _refresh_page_status once we know whether
        # this was only a cheap first pass or a finished full analysis.
        self._fit_content_columns()

    def _install_combo(self, child, im):
        combo = TargetCombo(self)
        combo.setObjectName("imageTarget")
        _scrollable_combo(combo)
        candidates = list(im.get("candidates") or [])
        if not any(c.get("id") == "keep" for c in candidates):
            candidates.append({"id": "keep", "label": "keep", "over": False})
        for cand in candidates:
            combo.addItem(_candidate_label(cand, im, self.error_threshold()), cand.get("id"))
            self._style_combo_row(combo, combo.count() - 1, cand, im)
        share = im.get("share_key") or ""
        chosen = self._intended_choice(im)
        combo.blockSignals(True)
        index = combo.findData(chosen)
        if index >= 0:
            combo.setCurrentIndex(index)
            self._style_combo_row(combo, index, candidates[index], im)
        combo.blockSignals(False)
        combo.setProperty("xref", im.get("xref"))
        combo.setProperty("share", share)
        try:
            signal = combo.currentIndexChanged[int]
        except Exception:
            signal = combo.currentIndexChanged
        signal.connect(lambda i, box=combo, item=child: self._on_target_changed(box, item, i))
        self._host_child_row(child, im.get("detail") or "", combo)

    def _intended_choice(self, im):
        """Target the combo should show, honoring a manual pick."""
        xref = im.get("xref") if im else None
        try:
            manual = xref is not None and int(xref) in getattr(self, "_manual_xrefs", set())
        except (TypeError, ValueError):
            manual = False
        share = (im or {}).get("share_key") or ""
        remembered = self._choices.get(share) or self._choices.get(str(xref) if xref is not None else "")
        if manual and remembered:
            return remembered
        if self.document_target() == "recommended" and not manual:
            rec = (im or {}).get("recommended_target")
            pending = any(c.get("pending") or c.get("unmeasured")
                          for c in (im or {}).get("candidates") or [])
            # "keep" is only a placeholder while heavy ladder steps are still
            # pending. After they are measured, use the smallest safe target.
            if rec and rec != "keep":
                return rec
            if rec == "keep" and pending:
                return rec
            from krop.imagetarget import choose_smallest
            best = choose_smallest((im or {}).get("candidates") or [], (im or {}).get("bytes") or 0)
            if best and best.get("id"):
                return best["id"]
            if rec:
                return rec
        return (remembered or (im or {}).get("chosen_target")
                or (im or {}).get("recommended_target") or (im or {}).get("target"))

    def _on_page_expanded(self, item):
        if item is None or item.parent() is not None:
            return
        try:
            page = int(item.data(0, _USER) or 0)
        except (TypeError, ValueError):
            return
        if page <= 0:
            return
        if not getattr(self, "_manual_running", False):
            return
        if self._scheduler.request_full(page - 1):
            self._submit_available()

    def _on_target_changed(self, combo, item, index):
        if combo.signalsBlocked() or self._selecting:
            return
        target = combo.itemData(index)
        if not target:
            return
        xref = combo.property("xref")
        share = str(combo.property("share") or "")
        self.tree.setCurrentItem(item)
        self._choose(xref, share, str(target))

    def _fill_document_target(self):
        from krop.imagetarget import document_target_ids, document_target_label
        box = getattr(self, "documentTarget", None)
        if box is None:
            return
        box.blockSignals(True)
        box.clear()
        current = getattr(self, "_document_target", "recommended") or "recommended"
        for tid in document_target_ids():
            box.addItem(document_target_label(tid), tid)
        index = box.findData(current)
        box.setCurrentIndex(index if index >= 0 else 0)
        box.blockSignals(False)

    def _reset_document_target_combo(self):
        self._document_target = "recommended"
        box = getattr(self, "documentTarget", None)
        if box is None:
            return
        box.blockSignals(True)
        index = box.findData("recommended")
        if index >= 0:
            box.setCurrentIndex(index)
        box.blockSignals(False)

    def _on_document_target(self, index):
        if self._selecting:
            return
        box = self.documentTarget
        tid = box.itemData(index)
        if not tid:
            return
        self.apply_document_target(str(tid))

    def document_target(self):
        return getattr(self, "_document_target", "recommended") or "recommended"

    def apply_document_target(self, target_id):
        """Queue a document-wide target. Encoding stays on the scheduler."""
        from krop.imagetarget import document_target_label
        tid = str(target_id or "recommended")
        self._document_target = tid
        self._bulk_active = True
        self._manual_xrefs = set()
        box = getattr(self, "documentTarget", None)
        if box is not None and box.currentData() != tid:
            box.blockSignals(True)
            index = box.findData(tid)
            if index >= 0:
                box.setCurrentIndex(index)
            box.blockSignals(False)
        label = document_target_label(tid)
        applied = 0
        fallback = 0
        pending = 0
        first = True
        for im in self._iter_images():
            xref = im.get("xref")
            if xref is None:
                continue
            want, used_fallback, ready = self._resolve_document_target(im)
            if not ready:
                pending += 1
                self._queue_bulk_measure(im, tid)
                continue
            current = (self._choices.get(str(im.get("share_key") or ""))
                       or self._choices.get(str(xref))
                       or im.get("chosen_target") or im.get("target"))
            if want and want != current:
                self._choose(xref, im.get("share_key") or "", want,
                             source="document", emit=first)
                first = False
            applied += 1
            if used_fallback:
                fallback += 1
        if not first:
            self.preview_changed.emit()
        self._update_bulk_status(applied=applied, fallback=fallback,
                                 pending=pending, label=label)
        return {"target": tid, "applied": applied, "fallback": fallback, "pending": pending}

    def _queue_bulk_measure(self, im, tid):
        """Measure and encode just this one target for this image, on the worker pool."""
        if tid in ("recommended", "keep", "", None) or im.get("xref") is None:
            return
        page_index = int(im.get("page") or 1) - 1
        key = ("measure", int(im.get("xref")), str(tid))
        if self._scheduler.has_job(key):
            return
        self._scheduler.add(key, {
            "kind": "measure", "path": self._path, "xref": int(im.get("xref")),
            "target": str(tid), "page": page_index, "lane": "choice", "bulk": True,
            "share": im.get("share_key") or "", "stored": int(im.get("bytes") or 0),
            "filt": im.get("filter_name") or "", "gen": self._ladder_gen,
        })
        _log_job("queued", {"kind": "measure", "page": page_index,
                            "xref": im.get("xref"), "target": tid, "bulk": True})
        self._wake.set()

    def queue_cleanup_jobs(self, jobs):
        """Encode 1-bit images for a Cleanup action on the analysis workers."""
        for payload in jobs or []:
            if not payload or payload.get("xref") is None:
                continue
            payload = dict(payload)
            payload["kind"] = "cleanup"
            payload.setdefault("lane", "choice")
            payload.setdefault("gen", self._ladder_gen)
            if self._path and not payload.get("path"):
                payload["path"] = self._path
            key = ("cleanup", int(payload["xref"]), str(payload.get("target")))
            self._scheduler.add(key, payload)
            _log_job("queued", {"kind": "cleanup", "page": payload.get("page"),
                                "xref": payload.get("xref"),
                                "target": payload.get("target")})
        if jobs:
            self._wake.set()

    def _iter_images(self):
        seen = set()
        for page in self._holder().get("pages") or []:
            if not page:
                continue
            for im in page.get("images") or []:
                xref = im.get("xref")
                if xref in seen:
                    continue
                seen.add(xref)
                yield im

    def _resolve_document_target(self, im):
        """Return (target_id, used_fallback, ready)."""
        tid = self.document_target()
        rec = im.get("recommended_target") or im.get("target") or "keep"
        if tid in ("recommended", None, ""):
            if im.get("recommended_target") or im.get("target"):
                return rec, False, True
            return None, False, False
        cands = {c.get("id"): c for c in im.get("candidates") or []}
        cand = cands.get(tid)
        if cand is not None and cand.get("unmeasured"):
            return None, False, False
        if cand is None:
            if not im.get("candidates") and not im.get("error"):
                return None, False, False
            return rec, True, True
        if cand.get("pending"):
            return tid, False, True
        if cand.get("over") or cand.get("refused"):
            # An explicit Target for all images is still applied; the row
            # stays marked over so the dropdown can show why.
            if tid not in ("recommended", "keep", None, ""):
                return tid, False, True
            return rec, True, True
        return tid, False, True

    def _reconcile_document_target(self, xref):
        # Default policy is Recommended (per image). Keep applying it after
        # a cheap first pass is upgraded, unless the user picked by hand.
        if not getattr(self, "_bulk_active", False) and self.document_target() != "recommended":
            return
        try:
            xref = int(xref)
        except (TypeError, ValueError):
            return
        if xref in getattr(self, "_manual_xrefs", set()):
            return
        im = self._find_image(xref)
        if im is None:
            return
        want, _used, ready = self._resolve_document_target(im)
        if not ready and self.document_target() not in ("recommended", "keep", "", None):
            self._queue_bulk_measure(im, self.document_target())
        if not ready or not want:
            return
        current = (self._choices.get(str(im.get("share_key") or ""))
                   or self._choices.get(str(xref))
                   or im.get("chosen_target") or im.get("target"))
        if want != current:
            self._choose(xref, im.get("share_key") or "", want, source="document")

    def _update_bulk_status(self, applied=None, fallback=None, pending=None, label=None):
        if not getattr(self, "_bulk_active", False):
            self._bulk_status = ""
            return
        from krop.imagetarget import document_target_label
        label = label or document_target_label(self.document_target())
        if applied is None or fallback is None or pending is None:
            applied = fallback = pending = 0
            for im in self._iter_images():
                _want, used_fallback, ready = self._resolve_document_target(im)
                if not ready:
                    pending += 1
                else:
                    applied += 1
                    if used_fallback:
                        fallback += 1
        try:
            total = applied + pending
            bar = getattr(self, "bulkProgress", None)
            if bar is not None:
                bar.setVisible(bool(pending) and total > 0)
                bar.setMaximum(max(1, total))
                bar.setValue(applied)
        except Exception:
            pass
        if pending:
            self._bulk_status = "Applying %s to all images… %d still being measured." % (label, pending)
        elif fallback:
            self._bulk_status = (
                "Applied %s to %d image(s); %d used a recommended target instead "
                "(over the error limit or unavailable)."
                % (label, applied, fallback))
        elif self.document_target() == "recommended":
            self._bulk_status = "Using the recommended target for each image."
        else:
            self._bulk_status = "Applied %s to %d image(s)." % (label, applied)
        data = self._holder()
        summary = data.get("summary") if data else None
        if summary:
            self._show_summary(summary)
        elif self._bulk_status:
            current = self.summary.text() or ""
            # Keep a short progress line visible even before the document summary exists.
            if "Applying " in current or "Applied " in current or current.endswith("…") or current.endswith("..."):
                pass
            self.summary.setText((current.split(" Applying ")[0].split(" Applied ")[0].strip() + " " + self._bulk_status).strip())

    def _choose(self, xref, share, target_id, source="user", emit=True):
        if source == "user" and xref is not None:
            try:
                self._manual_xrefs.add(int(xref))
            except (TypeError, ValueError):
                pass
        if source in ("user", "document") and xref is not None and getattr(self, "_path", None):
            try:
                from krop.pdfimage import drop_applied_cleanup, get_applied_cleanup
                rec = get_applied_cleanup(self._path, xref)
                if rec and str(rec.get("target") or "") != str(target_id):
                    drop_applied_cleanup(self._path, xref)
                    im = self._find_image(xref) or {}
                    self.cleanup_invalidated.emit({
                        "xref": int(xref),
                        "page": im.get("page"),
                        "old_target": rec.get("target"),
                        "new_target": str(target_id),
                    })
            except Exception:
                pass
        key = share or str(xref)
        token = self._tokens.get(key, 0) + 1
        self._tokens[key] = token
        self._choices[key] = target_id
        self._choices[str(xref)] = target_id
        if target_id == "keep":
            self._urgent = None
        else:
            self._urgent = (int(xref), str(target_id), token)
            self.prioritize(xref, target_id, token)
        if emit:
            self.preview_changed.emit()
        cached = self._encoded.get((key, target_id))
        cand = self._candidate(xref, target_id)
        if target_id == "keep" or cached or (cand and cand.get("est_bytes") is not None and not cand.get("pending")):
            fields = dict(cand or {"id": "keep", "label": "keep", "error_mae": 0, "error_max": 0})
            if cached:
                fields.update(cached)
            fields["id"] = target_id
            if target_id == "keep":
                fields.setdefault("error_mae", 0)
                fields.setdefault("error_max", 0)
                if fields.get("est_bytes") is None and cand:
                    fields["est_bytes"] = cand.get("est_bytes")
            self._apply_fields(xref, fields)
            return
        self._mark_pending(xref)

    def _candidate(self, xref, target_id):
        im = self._find_image(xref)
        for cand in (im or {}).get("candidates") or []:
            if cand.get("id") == target_id:
                return cand
        return None

    def _find_image(self, xref):
        for page in self._holder().get("pages") or []:
            if not page:
                continue
            for im in page.get("images") or []:
                if im.get("xref") == xref:
                    return im
        return None

    def _image_facts(self, xref):
        im = self._find_image(xref) or {}
        return int(im.get("bytes") or 0), im.get("filter_name") or ""

    def _mark_pending(self, xref):
        for page in (self._data or {}).get("pages") or []:
            if not page:
                continue
            row = self._row_for_page(page["page"])
            if row is None:
                continue
            for i in range(row.childCount()):
                child = row.child(i)
                if child.data(0, _XREF) == xref:
                    child.setText(3, "...")

    def _on_encoded(self, payload):
        key = payload.get("share") or str(payload.get("xref"))
        if payload.get("token") != self._tokens.get(key):
            return
        result = payload.get("result")
        if not result:
            return
        target = payload.get("target")
        self._encoded[(key, target)] = result
        result = dict(result)
        result["id"] = target
        self._apply_fields(payload.get("xref"), result)

    def _apply_fields(self, xref, fields):
        holder = self._holder()
        if not holder.get("pages"):
            return
        from krop.analyze import apply_chosen_target
        apply_chosen_target(holder, xref, fields)
        self._refresh_after_choice()

    def _reapply_choices(self):
        if not self._data or not self._choices:
            return
        from krop.analyze import apply_chosen_target
        seen = set()
        for page in self._data.get("pages") or []:
            if not page:
                continue
            for im in page.get("images") or []:
                key = im.get("share_key") or str(im.get("xref"))
                if key in seen:
                    continue
                chosen = self._choices.get(key) or self._choices.get(str(im.get("xref")))
                if not chosen or chosen == im.get("target"):
                    continue
                cand = None
                for item in im.get("candidates") or []:
                    if item.get("id") == chosen and item.get("est_bytes") is not None:
                        cand = item
                        break
                cached = self._encoded.get((key, chosen))
                if cached:
                    cand = dict(cand or {})
                    cand.update(cached)
                    cand["id"] = chosen
                if not cand:
                    continue
                seen.add(key)
                apply_chosen_target(self._data, im.get("xref"), cand)

    def _refresh_after_choice(self):
        data = self._holder()
        self._selecting = True
        try:
            for page in data.get("pages") or []:
                if not page:
                    continue
                row = self._row_for_page(page["page"])
                if row is None:
                    continue
                row.setText(5, _size_text(page.get("image_bytes"), page.get("image_est"), page.get("savings_pct")))
                for im in page.get("images") or []:
                    self._refresh_image_texts(row, im)
            summary = data.get("summary")
            if summary:
                self._show_summary(summary)
        finally:
            self._selecting = False
        self._refresh_page_status()

    def _refresh_image_texts(self, row, im):
        for i in range(row.childCount()):
            child = row.child(i)
            if child.data(0, _XREF) != im.get("xref"):
                continue
            child.setText(1, im.get("detail") or "")
            child.setText(3, im.get("target_text") or "")
            combo = self.target_combo(child)
            if combo is None:
                continue
            by_id = {c.get("id"): c for c in im.get("candidates") or []}
            combo.blockSignals(True)
            for index in range(combo.count()):
                cand = by_id.get(combo.itemData(index))
                if cand is None:
                    continue
                combo.setItemText(index, _candidate_label(cand, im, self.error_threshold()))
                self._style_combo_row(combo, index, cand, im)
            chosen = self._intended_choice(im)
            index = combo.findData(chosen)
            if index >= 0 and combo.currentIndex() != index:
                combo.setCurrentIndex(index)
            combo.blockSignals(False)
            _refresh_open_popup(combo)
            return

    def _style_combo_row(self, combo, index, cand, im):
        try:
            fg = Qt.ItemDataRole.ForegroundRole
            tip_role = Qt.ItemDataRole.ToolTipRole
        except AttributeError:
            fg = Qt.ForegroundRole
            tip_role = Qt.ToolTipRole
        if cand.get("over"):
            combo.setItemData(index, QBrush(QColor(160, 70, 0)), fg)
        else:
            combo.setItemData(index, None, fg)
        tip = _candidate_tip(cand, im, self.error_threshold())
        combo.setItemData(index, tip, tip_role)
        if combo.currentIndex() == index:
            combo.setToolTip(tip)

    def follow_page(self, page):
        """Select the row for this 1-based page. Does not change the viewer."""
        try:
            page = int(page)
        except (TypeError, ValueError):
            return
        if page < 1:
            return
        self._follow_page = page
        if getattr(self, "_scheduler", None) is not None:
            self._scheduler.set_focus(page - 1)
            self._drop_offscreen_previews(page - 1)
            if getattr(self, "_manual_running", False):
                self._queue_pending_ladder()
                self._submit_available()
        self._select_followed()
        self.focus_changed.emit(page)
        self.preview_changed.emit()
        self._refresh_progress()


    def cancel_pending(self):
        """Mark pages that are not done as cancelled. Done rows stay done."""
        self._cancelled = True
        self._refresh_page_status()

    def page_status_text(self, page):
        """Visible status label for a 1-based page, or empty if there is no row."""
        row = self._row_for_page(page)
        if row is None:
            return ""
        return row.text(STATUS_COL)

    def _measure_counts(self, rec):
        """Measured vs total candidates that still need a size/error reading."""
        done = 0
        total = 0
        for im in (rec or {}).get("images") or []:
            for cand in im.get("candidates") or []:
                if cand.get("id") == "keep":
                    continue
                total += 1
                if not cand.get("pending"):
                    done += 1
        return done, total

    def _page_is_complete(self, rec):
        """True only after a full analysis, every candidate measured, and a target chosen."""
        if not rec:
            return False
        images = rec.get("images") or []
        if not images:
            return True
        if rec.get("scan") != "full":
            return False
        for im in images:
            cands = im.get("candidates") or []
            if any(c.get("pending") for c in cands):
                return False
            chosen = im.get("chosen_target") or im.get("target")
            intended = self._intended_choice(im)
            if intended:
                if chosen != intended:
                    return False
            elif not chosen:
                return False
        return True

    def _analysis_active_pages(self):
        """1-based pages whose analysis or measurement is actually running."""
        if not getattr(self, "_manual_running", False):
            return set()
        pages = set()
        sched = getattr(self, "_scheduler", None)
        if sched is not None:
            pages.update(i + 1 for i in sched.analysis_activity())
        for job in list(getattr(self, "_p0_jobs", None) or []):
            payload = getattr(job, "payload", None) or {}
            if payload.get("kind") == "measure" and payload.get("page") is not None:
                if payload.get("gen") in (None, getattr(self, "_ladder_gen", None)):
                    pages.add(int(payload["page"]) + 1)
        return pages

    def _color_active_pages(self):
        win = self._color_win()
        if win is None:
            return set()
        from krop.textgroups import color_activity
        return set(i + 1 for i in color_activity(win))

    def _poll_activity(self):
        """Update rows as soon as workers start or stop, without waiting for a result."""
        try:
            tree = getattr(self, "tree", None)
            if tree is None or tree.topLevelItemCount() == 0:
                return
            analysis = self._analysis_active_pages()
            colors = self._color_active_pages()
            running = bool(getattr(self, "_manual_running", False))
            seen = (frozenset(analysis), frozenset(colors), running,
                    getattr(self, "_ladder_gen", None))
            if seen == getattr(self, "_activity_seen", None):
                return
            previous = getattr(self, "_activity_seen", None)
            self._activity_seen = seen
            if not getattr(self, "_manual_started", False):
                old_colors = previous[1] if previous else frozenset()
                for page in set(old_colors) | set(colors):
                    row = self._row_for_page(page)
                    if row is not None:
                        self._set_page_status(
                            row, "checking_colors" if page in colors else "not_analyzed")
                return
            if previous is None or previous[2] != running or previous[3] != seen[3]:
                self._refresh_page_status()
                return
            # Only rows entering or leaving active work need new state here.
            changed = set(previous[0]) ^ set(analysis)
            changed |= set(previous[1]) ^ set(colors)
            sched = getattr(self, "_scheduler", None)
            states = sched.page_scan_states() if sched is not None and sched.page_count > 0 else None
            for page in changed:
                row = self._row_for_page(page)
                if row is not None:
                    state, text = self._status_for_page(
                        page, states=states if states is not None else [],
                        active=(analysis, colors))
                    self._set_page_status(row, state, text)
        except RuntimeError:
            return

    def _status_for_page(self, page, states=None, active=None):
        state, text = self._base_status_for_page(page, states=states)
        if active is None:
            active = (self._analysis_active_pages(), self._color_active_pages())
        analysis, colors = active
        number = int(page)
        if number in analysis:
            # A page past its first pass is still being analyzed when its full
            # scan runs, although the scheduler records the first pass.
            if state == "measuring":
                return state, text
            return "analyzing", None
        if number in colors:
            return "checking_colors", None
        if state == "done" and (getattr(self, "_manual_running", False)
                                or getattr(self, "_color_wait", False)):
            win = self._color_win()
            if win is not None and getattr(win, "fileName", ""):
                known = getattr(win, "_toblack_inspect", None)
                if isinstance(known, dict) and (number - 1) not in known and not getattr(
                        win, "_color_analysis_failed", False):
                    return "waiting_colors", None
        return state, text

    def _base_status_for_page(self, page, states=None):
        rec = (self._pages or {}).get(int(page))
        sched = getattr(self, "_scheduler", None)
        state = None
        if states is None and sched is not None and sched.page_count > 0:
            states = sched.page_scan_states()
        if states is not None:
            index = int(page) - 1
            if 0 <= index < len(states):
                state = states[index]
        if state == "failed":
            return "failed", None
        if self._page_is_complete(rec):
            return "done", None
        if getattr(self, "_cancelled", False) or getattr(self, "_failed", False):
            return "cancelled", None
        if rec and rec.get("scan") == "full":
            measured, total = self._measure_counts(rec)
            if total and measured < total:
                return "measuring", "measuring %d/%d" % (measured, total)
            return "analyzing", None
        if state == "analyzing":
            return "analyzing", None
        if rec and rec.get("scan") == "cheap":
            return "first_pass", STATUS_FIRST_PASS
        if rec and rec.get("images"):
            measured, total = self._measure_counts(rec)
            if total and measured < total:
                return "measuring", "measuring %d/%d" % (measured, total)
            return "analyzing", None
        if rec:
            return "done", None
        return "queued", None

    def _set_page_status(self, row, state, text=None):
        label = text or _STATUS_LABELS.get(state, STATUS_QUEUED)
        key = "%s\n%s" % (state, label)
        tint = self._row_tint_kind(state)
        if row.data(STATUS_COL, _STATUS_KEY) == key and row.data(STATUS_COL, _TINT_KEY) == (tint or ""):
            # Every setData repaints and relayouts; a whole-tree refresh on a
            # big file must only touch rows whose status changed.
            return
        row.setData(STATUS_COL, _STATUS_KEY, key)
        row.setText(STATUS_COL, label)
        try:
            role = Qt.ItemDataRole.ForegroundRole
        except AttributeError:
            role = Qt.ForegroundRole
        color = QColor(_STATUS_COLORS.get(state, _STATUS_COLORS["queued"]))
        row.setData(STATUS_COL, role, QBrush(color))
        row.setData(0, role, QBrush(color))
        row.setToolTip(STATUS_COL, label)
        self._set_row_background(row, state)

    def _set_row_background(self, row, state):
        """Tint a page row: queued for analysis, or being analyzed now."""
        try:
            role = Qt.ItemDataRole.BackgroundRole
        except AttributeError:
            role = Qt.BackgroundRole
        kind = self._row_tint_kind(state)
        try:
            fg = Qt.ItemDataRole.ForegroundRole
        except AttributeError:
            fg = Qt.ForegroundRole
        row.setData(STATUS_COL, _TINT_KEY, kind or "")
        if kind is None:
            brush = QBrush()
        else:
            brush = QBrush(QColor(_ROW_BACKGROUNDS[kind]))
        for col in range(row.columnCount()):
            row.setBackground(col, brush)
        if kind is None:
            # Back to the normal theme text, except the status colors.
            color = QColor(_STATUS_COLORS.get(state, _STATUS_COLORS["queued"]))
            for col in range(row.columnCount()):
                row.setData(col, fg, None)
            row.setData(STATUS_COL, fg, QBrush(color))
            row.setData(0, fg, QBrush(color))
        else:
            dark = QBrush(QColor(_ROW_TEXT))
            for col in range(row.columnCount()):
                row.setData(col, fg, dark)
        active = kind == "analyzing"
        was_active = row.data(0, _ACTIVE_FONT_KEY) == "1"
        if active != was_active:
            row.setData(0, _ACTIVE_FONT_KEY, "1" if active else "")
            for col in range(row.columnCount()):
                if active:
                    font = QFont(self.tree.font())
                    font.setBold(True)
                    row.setFont(col, font)
                else:
                    row.setData(col, _FONT_ROLE, None)

    def _row_tint_kind(self, state):
        """'queued', 'analyzing', or None for a page row in this state."""
        running = bool(getattr(self, "_manual_running", False))
        if state == "checking_colors":
            return "analyzing"
        if state == "waiting_colors":
            return "queued"
        if state == "queued" or (state == "first_pass" and running):
            return "queued"
        if state in _ACTIVE_STATES and running:
            return "analyzing"
        return None

    def _refresh_page_status(self):
        self._throttled("status", self._refresh_page_status_now)

    def _refresh_page_status_now(self):
        sched = getattr(self, "_scheduler", None)
        states = None
        if sched is not None and sched.page_count > 0:
            states = sched.page_scan_states()   # once, not once per row
        active = (self._analysis_active_pages(), self._color_active_pages())
        for i in range(self.tree.topLevelItemCount()):
            row = self.tree.topLevelItem(i)
            page = self._page_of(row)
            if not page:
                continue
            state, text = self._status_for_page(
                page, states=states if states is not None else [], active=active)
            self._set_page_status(row, state, text)
        self._fit_content_columns()

    def _row_for_page(self, page):
        # Indexed: a linear search per arriving page was O(pages^2) on big files.
        rows = getattr(self, "_row_index", None)
        item = rows.get(page) if rows else None
        if item is not None:
            try:
                if (item.treeWidget() is self.tree and item.parent() is None
                        and item.data(0, _USER) == page):
                    return item
            except RuntimeError:
                pass
        found = None
        rows = {}
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            key = it.data(0, _USER)
            if key is not None and key not in rows:
                rows[key] = it
            if found is None and key == page:
                found = it
        self._row_index = rows
        return found

    def _page_of(self, item):
        if item is None:
            return None
        page = item.data(0, _USER)
        if not page:
            return None
        try:
            return int(page)
        except (TypeError, ValueError):
            return None

    def _select_followed(self):
        page = self._follow_page
        if not page:
            return
        current = self.tree.currentItem()
        # A child of this page stays selected so keyboard movement is not yanked back.
        if self._page_of(current) == page:
            self._selecting = True
            try:
                self.tree.scrollToItem(current)
            finally:
                self._selecting = False
            return
        item = self._row_for_page(page)
        if item is None:
            return
        self._selecting = True
        try:
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)
        finally:
            self._selecting = False
        self.highlight_requested.emit(0)

    def _xref_of(self, item):
        if item is None:
            return None
        xref = item.data(0, _XREF)
        try:
            return int(xref) if xref else None
        except (TypeError, ValueError):
            return None

    def _pages_of(self, item):
        if item is None:
            return []
        raw = item.data(0, _PAGES)
        if raw:
            try:
                return [int(part) for part in str(raw).split(",") if part]
            except ValueError:
                pass
        page = self._page_of(item)
        return [page] if page else []

    def _request(self, item):
        if self._selecting:
            return
        page = self._page_of(item)
        if not page:
            return
        xref = self._xref_of(item)
        pages = self._pages_of(item)
        # A shared image is highlighted on the page already on screen.
        if xref and self._follow_page in pages:
            self.highlight_requested.emit(int(xref))
            return
        if self._pending_nav == page:
            return
        self._pending_nav = page
        self.page_requested.emit(page)
        self.highlight_requested.emit(int(xref) if xref else 0)
        QTimer.singleShot(0, self._clear_pending)

    def _clear_pending(self):
        self._pending_nav = None

    def _on_current_changed(self, current, _previous):
        self._request(current)

    def _on_clicked(self, item, _column):
        self._request(item)

    def _on_selection_changed(self):
        self._request(self.tree.currentItem())

    def _clicked(self, item, _column):
        # Kept for tests that call the handler directly.
        self._on_clicked(item, _column)


def _over_phrase(cand, limit):
    """Name the test that actually failed. Never claim a > b when a is not greater."""
    parts = []
    try:
        mae_lim = float(limit) if limit is not None else None
    except (TypeError, ValueError):
        mae_lim = None
    tail = None if mae_lim is None else max(16.0, mae_lim * 4.0)
    if cand.get("gate") == "max":
        mx = cand.get("error_max")
        if mx is not None and mae_lim is not None and float(mx) > mae_lim:
            return "max err %d > %s (over limit)" % (int(round(float(mx))), _limit_text(mae_lim))
        return "over limit" if cand.get("over") else ""
    mae = cand.get("error_mae")
    if mae is not None and mae_lim is not None and float(mae) > mae_lim:
        parts.append("mae %.1f > %s" % (float(mae), _limit_text(mae_lim)))
    p995 = cand.get("error_p995")
    if p995 is not None and tail is not None and float(p995) > tail:
        parts.append("p99.5 %.1f > %s" % (float(p995), _limit_text(tail)))
    if not parts:
        return "over limit"
    return " and ".join(parts) + " (over limit)"


class TargetCombo(QComboBox):
    """A target dropdown whose popup is as wide as its longest item, or the panel."""

    def __init__(self, panel, parent=None):
        QComboBox.__init__(self, parent)
        self._panel = panel

    def showPopup(self):
        self._fit_popup_width()
        QComboBox.showPopup(self)
        self._fit_popup_width()
        QTimer.singleShot(0, self._fit_popup_width)

    def _text_width(self, text):
        fm = self.fontMetrics()
        if hasattr(fm, "horizontalAdvance"):
            return fm.horizontalAdvance(text)
        return fm.width(text)

    def _panel_width(self):
        panel = self._panel
        if panel is None:
            return 0
        tree = getattr(panel, "tree", None)
        if tree is not None and tree.viewport() is not None:
            return tree.viewport().width()
        return panel.width()

    def _fit_popup_width(self):
        view = self.view()
        if view is None:
            return
        widest = self.width()
        for i in range(self.count()):
            widest = max(widest, self._text_width(self.itemText(i)) + 36)
        widest = max(widest, int(self._panel_width()))
        if widest <= 0:
            return
        view.setMinimumWidth(widest)
        container = view.parentWidget()
        if container is not None:
            container.setMinimumWidth(widest)
            container.resize(max(container.width(), widest), container.height())

def _scrollable_combo(combo):
    """A short list with a scrollbar. Native macOS/Fusion popups ignore maxVisibleItems."""
    view = QListView()
    try:
        scroll = Qt.ScrollBarPolicy.ScrollBarAsNeeded
    except AttributeError:
        scroll = Qt.ScrollBarAsNeeded
    view.setVerticalScrollBarPolicy(scroll)
    combo.setView(view)
    combo.setMaxVisibleItems(15)
    combo.setStyleSheet("QComboBox { combobox-popup: 0; }")


def _limit_text(limit):
    if limit is None:
        return None
    value = float(limit)
    if abs(value - round(value)) < 1e-6:
        return str(int(round(value)))
    return "%g" % value


def _candidate_label(cand, image=None, limit=None):
    """Dropdown text: structure, error, size, and why a row is orange or unfinished."""
    if cand.get("id") == "keep":
        text = ""
        if image is not None and image.get("keep_text"):
            text = image.get("keep_text")
        elif cand.get("label") and str(cand.get("label")).startswith("keep:"):
            text = cand.get("label")
        else:
            text = "keep"
        if "mae" not in text:
            text += "  mae 0"
        return text
    label = cand.get("label") or cand.get("id") or ""
    if cand.get("note"):
        return "%s  %s" % (label, cand.get("note"))
    if cand.get("unmeasured"):
        # Listed so it can be picked; picking it measures just this entry.
        return "%s  \u2014" % label
    if cand.get("pending"):
        return "%s  measuring…" % label
    bits = [label]
    if cand.get("error_mae") is not None and not cand.get("over"):
        bits.append("mae %.1f" % float(cand["error_mae"]))
    if cand.get("est_bytes") is not None:
        bits.append(_fmt_bytes(cand["est_bytes"]))
    pct = cand.get("savings_pct")
    if pct is not None and not cand.get("over"):
        pct = float(pct)
        if pct > 0.5:
            bits.append("%.0f%% smaller" % pct)
        elif pct < -0.5:
            bits.append("%.0f%% larger" % (-pct))
    if cand.get("over"):
        bits.append(_over_phrase(cand, limit))
    return "  ".join(bits)


def _page_target_tip(page):
    """What the Target column means on a page row."""
    token = (page or {}).get("target") or ""
    scan = (page or {}).get("scan") or ""
    bits = [
        "This is a label for the page as a whole, not the storage format of one image."
    ]
    if token == "color":
        bits.append("color: the page is treated as having color.")
    elif token == "bw-1":
        bits.append("bw-1: the page is black and white (1 bit).")
    elif str(token).startswith("gray-"):
        bits.append("%s: the page is gray, with this suggested bit depth." % token)
    elif token:
        bits.append("The current page label is %s." % token)
    if scan == "cheap":
        bits.append("A first, quick pass. A fuller analysis may change this, and the image dropdowns, when that page is finished.")
    elif scan == "full":
        bits.append("Full analysis of this page is done. Each image dropdown defaults to the smallest safe target unless you picked one.")
    bits.append("On an image row, the dropdown is what Save writes. keep means leave the original stream unchanged.")
    return " ".join(bits)


def _candidate_tip(cand, image=None, limit=None):
    shown = _limit_text(limit)
    if cand.get("id") == "keep":
        return ("keep: leave the original stream unchanged on Save. "
                "Mean error 0. " + _candidate_label(cand, image, limit))
    if cand.get("note_detail"):
        return cand.get("note_detail")
    if cand.get("note"):
        return cand.get("note")
    if cand.get("pending"):
        return "measuring… means the size and error are still being computed."
    if cand.get("over"):
        return ("Orange because %s. The limit is the mean and the 99.5th percentile "
                "of absolute error, not the single worst pixel. You can still choose it. "
                "If you do, this is the storage format written on Save."
                % _over_phrase(cand, limit))
    return ("This is the storage format written on Save if you choose it. "
            + _candidate_label(cand, image, limit))


def _refresh_open_popup(combo):
    """Push new labels into a combo whose popup is already open."""
    view = combo.view()
    model = combo.model()
    if model is not None and model.rowCount():
        try:
            top = model.index(0, 0)
            bottom = model.index(model.rowCount() - 1, 0)
            model.dataChanged.emit(top, bottom)
        except Exception:
            pass
    if view is not None:
        if view.isVisible():
            view.reset()
        view.viewport().update()
    current = combo.currentIndex()
    if current >= 0:
        combo.setCurrentIndex(current)


def _fmt_bytes(n):
    n = int(n or 0)
    if n < 1024:
        return "%d B" % n
    return "%.1f KB" % (n / 1024.0)


def _size_text(current, estimate, pct):
    if not current and not estimate:
        return ""
    if pct is None:
        pct_s = ""
    elif pct > 0.5:
        pct_s = "%.0f%% smaller" % pct
    elif pct < -0.5:
        pct_s = "%.0f%% larger" % (-pct)
    else:
        pct_s = "0%"
    return "%s → %s %s" % (_fmt_bytes(current), _fmt_bytes(estimate), pct_s)
