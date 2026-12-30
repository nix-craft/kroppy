# -*- coding: utf-8 -*-
"""Advanced tab groups for removing text by regex and flattening vector colors.

The matching, redaction, and color logic live in krop.regexstrip and
krop.toblack. Both are copies of standalone desky-scan-tools scripts
(pdf-regex-strip.py, pdf-to-black.py) and must be kept in sync with them.

Regex is select, then act: Find outlines matches in red (an overlay that is
never saved) and counts them; the action buttons act on that selection. More
actions can be added by appending to win._text_actions.
"""
import re
import time

from krop.qt import *
from krop.activitylog import log

HINT_NO_FILE = "Open a PDF first."
HINT_NEED_REGEX = "Type a regular expression, then press Find."
HINT_NEED_FIND = "Press Find first; actions work on what Find selected."
HINT_DELETE_QUEUED = "Delete is queued; it is applied when you Save."
HINT_TOBLACK_NO_FILE = "Open a PDF first."
HINT_TOBLACK_NO_PAGE = "Nothing to flatten on this page: no colored vector fills or strokes."
HINT_TOBLACK_NONE = "Nothing to flatten: no colored vector fills or strokes."
HINT_TOBLACK_RUNNING = "Flatten is running."
HINT_TOBLACK_SCANNING = "Scanning colors\u2026 %d/%d pages"
HINT_TOBLACK_PAGE_SCANNING = "Scanning colors\u2026 this page is not scanned yet."
HINT_TOBLACK_CANCELLED = "Color scan stopped. Click Scan colors to resume with the pages not scanned yet."
HINT_TOBLACK_NOT_SCANNED = ("Colors not checked yet. This page is checked while the Advanced tab "
                           "is showing; Scan colors checks every page.")
HINT_TOBLACK_PARTIAL = ("Flatten all pages flattens only the colored pages found so far "
                        "(%d of %d pages checked). Scan colors checks the rest.")
SCAN_TIP_IDLE = ("Check every page for colored vector fills and strokes, so Flatten all pages "
                 "knows which pages to change. Click again to stop; pages already checked are "
                 "kept and a later click resumes with the rest. Opening a file does not scan.")
SCAN_TIP_RUNNING = "The color scan is running. Click to stop it; pages already checked are kept."
SCAN_TIP_DONE = "Every page has been checked for colored vector fills and strokes."
SCAN_TIP_NO_FILE = "Open a PDF first."
HINT_TOBLACK_FAILED = "Color scan failed; see the log."


def _settings():
    return QSettings()


def _tr(win, text):
    return win.tr(text)


def setup_text_groups(win):
    """Build the Text and Vector colors groups and put them under Cleanup."""
    try:
        grow = QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        expanding = QSizePolicy.Policy.Expanding
        wrap = QPlainTextEdit.LineWrapMode.WidgetWidth
    except AttributeError:
        grow = QFormLayout.AllNonFixedFieldsGrow
        expanding = QSizePolicy.Expanding
        wrap = QPlainTextEdit.WidgetWidth

    parent = win.ui.tabAdvanced

    # ---- Text group -----------------------------------------------------
    group = QGroupBox(_tr(win, "Text"), parent)
    group.setObjectName("groupText")
    group.setToolTip(_tr(win,
        "Find text that matches a regular expression, outline each match in red, "
        "and then act on it. Find only selects; Delete matches removes the text "
        "in the preview right away, and Save writes it. The source file is never changed."))
    form = QFormLayout(group)
    form.setFieldGrowthPolicy(grow)
    win._text_tip_widgets = [group]

    regex_tip = _tr(win,
        "A Python regular expression, for example  CONFIDENTIAL  or  \\d{3}-\\d{4}. "
        "Matched per text line. Changing or clearing it removes the red outlines "
        "and the selection.")
    win.labelRegex = QLabel(_tr(win, "Regex"), group)
    win.labelRegex.setObjectName("textLabelRegex")
    win.labelRegex.setToolTip(regex_tip)
    win.editRegex = QLineEdit(group)
    win.editRegex.setObjectName("textRegex")
    win.editRegex.setToolTip(regex_tip)
    win.editRegex.setMinimumWidth(40)
    form.addRow(win.labelRegex, win.editRegex)

    win.checkRegexMatchOnly = QCheckBox(_tr(win, "Match only, not the whole line"), group)
    win.checkRegexMatchOnly.setObjectName("textMatchOnly")
    win.checkRegexMatchOnly.setToolTip(_tr(win,
        "Off (default): the whole text line that contains a match is selected "
        "and removed. On: only the matched characters are selected and removed."))
    form.addRow(win.checkRegexMatchOnly)

    win.checkRegexIgnoreCase = QCheckBox(_tr(win, "Ignore case"), group)
    win.checkRegexIgnoreCase.setObjectName("textIgnoreCase")
    win.checkRegexIgnoreCase.setToolTip(_tr(win,
        "Match upper and lower case letters alike."))
    form.addRow(win.checkRegexIgnoreCase)

    find_tip = _tr(win,
        "Find every match of the regex in the page text, show how many matches "
        "and on how many pages, and outline each one in red on the page. "
        "The outlines are only a preview and are never saved.")
    delete_tip = _tr(win,
        "Remove the selected text for real (not just hide it) from the preview "
        "now, as pdf-regex-strip does, and from the file you Save. Images and "
        "line art are left alone. The source file is never changed.")
    win.btnRegexFind = QPushButton(_tr(win, "Find"), group)
    win.btnRegexFind.setObjectName("textFind")
    win.btnRegexFind.setToolTip(find_tip)
    win.btnRegexDelete = QPushButton(_tr(win, "Delete matches"), group)
    win.btnRegexDelete.setObjectName("textDelete")
    win.btnRegexDelete.setToolTip(delete_tip)
    win._text_find_tip = find_tip
    win._text_delete_tip = delete_tip
    buttons = QWidget(group)
    buttons.setObjectName("textActionButtons")
    row = QHBoxLayout(buttons)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(win.btnRegexFind)
    row.addWidget(win.btnRegexDelete)
    form.addRow(buttons)

    win.labelRegexHint = QLabel(group)
    win.labelRegexHint.setObjectName("textHint")
    win.labelRegexHint.setWordWrap(True)
    win.labelRegexHint.setToolTip(_tr(win,
        "Why a button is greyed out, and what to do next."))
    form.addRow(win.labelRegexHint)

    win.textRegexResults = QPlainTextEdit(group)
    win.textRegexResults.setObjectName("textResults")
    win.textRegexResults.setReadOnly(True)
    win.textRegexResults.setUndoRedoEnabled(False)
    win.textRegexResults.setLineWrapMode(wrap)
    win.textRegexResults.setSizePolicy(expanding, expanding)
    win.textRegexResults.setMinimumHeight(
        int(win.textRegexResults.fontMetrics().lineSpacing()) * 3 + 8)
    win.textRegexResults.setPlaceholderText(_tr(win, "Find results appear here."))
    win.textRegexResults.setToolTip(_tr(win,
        "The result of the last Find: how many matches on how many pages, "
        "with the count for each page, and whether Delete is queued."))
    form.addRow(win.textRegexResults)
    win._text_tip_widgets.extend([
        win.labelRegex, win.editRegex, win.checkRegexMatchOnly,
        win.checkRegexIgnoreCase, win.btnRegexFind, win.btnRegexDelete,
        win.labelRegexHint, win.textRegexResults])

    # Actions that work on the selection. Append more here later.
    win._text_actions = [{
        "id": "delete", "button": win.btnRegexDelete,
        "tip": delete_tip, "run": lambda: run_delete(win),
    }]
    win._text_selection = None   # {"pattern", "ignore_case", "whole_line", "count", "pages"}
    win._text_delete_pending = None
    win._text_regex_applied = []  # redactions already applied to the preview

    win.editRegex.textChanged.connect(lambda *_a: clear_selection(win, "regex changed"))
    win.checkRegexMatchOnly.toggled.connect(lambda *_a: clear_selection(win, "mode changed"))
    win.checkRegexIgnoreCase.toggled.connect(lambda *_a: clear_selection(win, "mode changed"))
    win.editRegex.returnPressed.connect(lambda: run_find(win))
    win.btnRegexFind.clicked.connect(lambda *_a: run_find(win))
    win.btnRegexDelete.clicked.connect(lambda *_a: run_action(win, "delete"))

    # ---- Vector colors group -------------------------------------------
    vgroup = QGroupBox(_tr(win, "Vector colors"), parent)
    vgroup.setObjectName("groupToBlack")
    vgroup.setToolTip(_tr(win,
        "Turn colored vector fills and strokes (text, lines, shapes) into plain "
        "DeviceGray black, as pdf-to-black does. Images are not changed. "
        "Flatten this page or Flatten all pages applies the change now and "
        "shows it in the preview; Save writes it. The source file is never changed."))
    vform = QFormLayout(vgroup)
    vform.setFieldGrowthPolicy(grow)
    win.checkToBlackKeepWhite = QCheckBox(_tr(win, "Keep white and near-white"), vgroup)
    win.checkToBlackKeepWhite.setObjectName("toBlackKeepWhite")
    win.checkToBlackKeepWhite.setToolTip(_tr(win,
        "On (default): white and near-white fills stay white, so knockouts and "
        "paper-colored backgrounds are not blackened. Off: every color, "
        "including white, becomes black. A page already flattened is not "
        "redone if you change this; reopen the file to start over."))
    win.checkToBlackKeepWhite.setChecked(
        str(_settings().value("ToBlack/KeepWhite", "true")).lower() == "true")
    vform.addRow(win.checkToBlackKeepWhite)
    this_tip = _tr(win,
        "Rewrite colored vector fills and strokes on this page to DeviceGray "
        "black now, and show the result in the preview. Images are left alone. "
        "Save writes the flattened page. The source file is never changed.")
    all_tip = _tr(win,
        "Rewrite colored vector fills and strokes on every page to DeviceGray "
        "black now, and show the result in the preview. Images are left alone. "
        "Save writes the flattened pages. The source file is never changed.")
    win.btnToBlackPage = QPushButton(_tr(win, "Flatten this page"), vgroup)
    win.btnToBlackPage.setObjectName("toBlackThisPage")
    win.btnToBlackPage.setToolTip(this_tip)
    win.btnToBlackAll = QPushButton(_tr(win, "Flatten all pages"), vgroup)
    win.btnToBlackAll.setObjectName("toBlackAllPages")
    win.btnToBlackAll.setToolTip(all_tip)
    win._toblack_this_tip = this_tip
    win._toblack_all_tip = all_tip
    buttons = QWidget(vgroup)
    buttons.setObjectName("toBlackActionButtons")
    row = QHBoxLayout(buttons)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(win.btnToBlackPage)
    row.addWidget(win.btnToBlackAll)
    vform.addRow(buttons)
    win.btnColorScan = QPushButton(_tr(win, "Scan colors"), vgroup)
    win.btnColorScan.setObjectName("colorScanAll")
    win.btnColorScan.setToolTip(_tr(win, SCAN_TIP_IDLE))
    win.btnColorScan.clicked.connect(lambda *_a: toggle_color_scan(win))
    vform.addRow(win.btnColorScan)
    win.labelToBlackHint = QLabel(vgroup)
    win.labelToBlackHint.setObjectName("toBlackHint")
    win.labelToBlackHint.setWordWrap(True)
    win.labelToBlackHint.setToolTip(_tr(win,
        "Why a flatten button is greyed out: there is no PDF open, the page "
        "or document has no colored vector fills or strokes, or a run is in progress."))
    vform.addRow(win.labelToBlackHint)
    win.textToBlackResults = QPlainTextEdit(vgroup)
    win.textToBlackResults.setObjectName("toBlackResults")
    win.textToBlackResults.setReadOnly(True)
    win.textToBlackResults.setUndoRedoEnabled(False)
    win.textToBlackResults.setLineWrapMode(wrap)
    win.textToBlackResults.setSizePolicy(expanding, expanding)
    win.textToBlackResults.setMinimumHeight(
        int(win.textToBlackResults.fontMetrics().lineSpacing()) * 4 + 8)
    win.textToBlackResults.setPlaceholderText(_tr(win,
        "Results of the last flatten run appear here."))
    win.textToBlackResults.setToolTip(_tr(win,
        "Results of the last flatten run: for each page, how many color operators "
        "were rewritten (fills and strokes) and how long it took, plus a total "
        "and any pages skipped because they had no colored vector ops."))
    vform.addRow(win.textToBlackResults)
    win._text_tip_widgets.extend([
        vgroup, win.checkToBlackKeepWhite, win.btnToBlackPage, win.btnToBlackAll,
        win.labelToBlackHint, win.textToBlackResults, win.btnColorScan])
    win._toblack_applied = {}
    win._toblack_inspect = {}
    win._toblack_running = False
    win._toblack_gen = getattr(win, "_toblack_gen", 0)
    win.checkToBlackKeepWhite.toggled.connect(lambda *_a: _on_toblack_keep_white_changed(win))
    win.btnToBlackPage.clicked.connect(lambda *_a: run_toblack_action(win, "page"))
    win.btnToBlackAll.clicked.connect(lambda *_a: run_toblack_action(win, "all"))
    tabs = getattr(win.ui, "tabWidget", None)
    if tabs is not None:
        tabs.currentChanged.connect(lambda *_a: follow_color_page(win))
    sync_toblack_actions(win)


    advanced = getattr(win.ui, "verticalLayout_5", None)
    anchor = getattr(win, "cleanupGroup", None)
    if advanced is not None:
        index = advanced.indexOf(anchor) if anchor is not None else -1
        if index >= 0:
            advanced.insertWidget(index + 1, group)
            advanced.insertWidget(index + 2, vgroup)
        else:
            at = max(0, advanced.count() - 1)
            advanced.insertWidget(at, group)
            advanced.insertWidget(at + 1, vgroup)
    else:
        parent.layout().addWidget(group)
        parent.layout().addWidget(vgroup)
    win.textGroup = group
    win.toBlackGroup = vgroup
    sync_text_actions(win)


# ---- helpers -------------------------------------------------------------

def _has_file(win):
    viewer = getattr(win, "viewer", None)
    return bool(getattr(win, "fileName", "")) and viewer is not None and not viewer.isEmpty()


def _pattern_error(win):
    text = win.editRegex.text()
    if not text:
        return None
    try:
        re.compile(text)
    except re.error as err:
        return str(err)
    return None


def _mode_label(whole_line):
    return "whole-line" if whole_line else "match-only"


def sync_text_actions(win):
    """Grey out buttons that have nothing to act on, and say why."""
    find = getattr(win, "btnRegexFind", None)
    if find is None:
        return
    has_file = _has_file(win)
    text = win.editRegex.text()
    bad = _pattern_error(win)
    can_find = has_file and bool(text) and bad is None
    find.setEnabled(can_find)
    selection = win._text_selection
    pending = win._text_delete_pending
    hint = ""
    if not has_file:
        find_why = HINT_NO_FILE
    elif not text:
        find_why = HINT_NEED_REGEX
    elif bad is not None:
        find_why = "Not a valid regular expression: %s" % bad
    else:
        find_why = ""
    find.setToolTip(win._text_find_tip if can_find else find_why)
    for action in win._text_actions:
        has_sel = bool(selection and selection.get("count"))
        queued = bool(pending) if action["id"] == "delete" else False
        ok = has_sel and not queued
        action["button"].setEnabled(ok)
        if ok:
            action["button"].setToolTip(action["tip"])
        elif queued:
            action["button"].setToolTip(HINT_DELETE_QUEUED)
        elif selection is not None and not selection.get("count"):
            action["button"].setToolTip("Nothing to act on: Find found no matches.")
        else:
            action["button"].setToolTip(HINT_NEED_FIND)
    if not can_find:
        hint = find_why
    elif pending:
        hint = HINT_DELETE_QUEUED
    elif selection is None:
        hint = HINT_NEED_FIND
    elif not selection.get("count"):
        hint = "No matches. Try a different regex or turn off Match only."
    win.labelRegexHint.setText(hint)
    win.labelRegexHint.setVisible(bool(hint))


def clear_selection(win, why="cleared"):
    """Drop red outlines, selection, and any queued delete."""
    had = win._text_selection is not None or win._text_delete_pending is not None
    win._text_selection = None
    win._text_delete_pending = None
    viewer = getattr(win, "viewer", None)
    if viewer is not None:
        try:
            viewer.clearTextMatches()
            viewer.update()
        except Exception:
            pass
    win.textRegexResults.clear()
    if had:
        log("REGEX", "selection cleared (%s)" % why)
    sync_text_actions(win)


def text_on_file_changed(win):
    """A new file was opened: the old selection no longer applies."""
    if getattr(win, "_text_actions", None) is None:
        return
    win._text_regex_applied = []
    viewer = getattr(win, "viewer", None)
    if viewer is not None:
        viewer._text_redact_ops = []
        viewer._text_redacted = {}
    clear_selection(win, "file changed")
    # No whole-file color scan on open. The page shown in the viewer is
    # checked shortly after it is drawn; the whole file is scanned by
    # Scan colors or Analyze all.
    reset_toblack_state(win, inspect=False)
    schedule_shown_page_check(win)


def run_find(win):
    """Find matches, count them, and outline them in red on the pages."""
    if not win.btnRegexFind.isEnabled():
        return
    from krop.regexstrip import find_matches
    pattern = win.editRegex.text()
    whole = not win.checkRegexMatchOnly.isChecked()
    ignore = win.checkRegexIgnoreCase.isChecked()
    t0 = time.perf_counter()
    try:
        doc = getattr(win.viewer, "_pdfdoc", None)
        res = find_matches(win.fileName, pattern, ignore_case=ignore,
                           whole_line=whole, doc=doc)
    except Exception as err:
        win.textRegexResults.setPlainText("Find failed: %s" % err)
        log("REGEX", "find failed pattern=%r: %r" % (pattern, err))
        return
    pages = res["pages"]
    count = int(res["count"])
    win._text_delete_pending = None
    win._text_selection = {
        "pattern": pattern, "ignore_case": ignore, "whole_line": whole,
        "count": count, "pages": {k: len(v) for k, v in pages.items()},
    }
    viewer = win.viewer
    viewer.setTextMatches(pages)
    viewer.update()
    npages = len(pages)
    lines = ["%d %s on %d %s (%s)" % (
        count, "match" if count == 1 else "matches",
        npages, "page" if npages == 1 else "pages", _mode_label(whole))]
    for k in sorted(pages):
        lines.append("page %d: %d" % (k + 1, len(pages[k])))
    win.textRegexResults.setPlainText("\n".join(lines))
    log("REGEX", "find pattern=%r mode=%s ignore_case=%s matches=%d pages=%d time=%.0fms" % (
        pattern, _mode_label(whole), ignore, count, npages,
        (time.perf_counter() - t0) * 1000.0))
    for pi, details in (res.get("hits") or {}).items():
        for det in details:
            box = det.get("box") or ()
            box_s = "[%.2f,%.2f,%.2f,%.2f]" % tuple(box) if len(box) == 4 else "[]"
            log("REGEX", "find page=%d box=%s text=%r" % (pi + 1, box_s, det.get("text")))
            for op in det.get("ops") or []:
                log("REGEX", "find op page=%d %s font=%s size=%s xy=(%.2f,%.2f) text=%r" % (
                    pi + 1, op.get("op"), op.get("font"), op.get("size"),
                    op.get("x") or 0, op.get("y") or 0, op.get("text")))
    sync_text_actions(win)


def run_action(win, action_id):
    for action in win._text_actions:
        if action["id"] == action_id and action["button"].isEnabled():
            action["run"]()
            return


def run_delete(win):
    """Redact the selection in the in-memory document the preview shows, now."""
    sel = win._text_selection
    if not sel or not sel.get("count"):
        return
    viewer = getattr(win, "viewer", None)
    doc = getattr(viewer, "_pdfdoc", None) if viewer is not None else None
    if doc is None:
        return
    from krop.regexstrip import redact_doc
    t0 = time.perf_counter()
    page_idxs = list(sel.get("pages") or [])
    try:
        res = redact_doc(doc, sel["pattern"], ignore_case=sel["ignore_case"],
                         whole_line=sel["whole_line"], pages=page_idxs or None)
        preview = getattr(viewer, "_preview_doc", None)
        if preview is not None:
            redact_doc(preview, sel["pattern"], ignore_case=sel["ignore_case"],
                       whole_line=sel["whole_line"], pages=page_idxs or None)
    except Exception as err:
        import traceback
        log("ERROR", "REGEX delete failed: %s" % traceback.format_exc().rstrip())
        win.textRegexResults.appendPlainText("Delete failed: %s" % err)
        win.showWarning(win.tr("Text was not removed"),
                        win.tr("The matching text could not be removed: %s") % err)
        return
    op = {
        "pattern": sel["pattern"], "ignore_case": sel["ignore_case"],
        "whole_line": sel["whole_line"], "pages": list(page_idxs),
        "count": int(res.get("areas") or sel["count"]),
    }
    applied = list(getattr(win, "_text_regex_applied", None) or [])
    applied.append(op)
    win._text_regex_applied = applied
    viewer._text_redact_ops = applied
    win._text_delete_pending = None
    win._text_selection = None
    try:
        viewer.clearTextMatches()
        if viewer._images:
            if page_idxs:
                for idx in page_idxs:
                    if 0 <= idx < len(viewer._images):
                        viewer._images[idx] = None
            else:
                viewer._images = [None for _ in viewer._images]
        viewer.setCurrentPageIndex(viewer.currentPageIndex)
        viewer.update()
        if hasattr(win, "_updatePreview"):
            win._updatePreview()
    except Exception:
        pass
    n = int(res.get("areas") or 0)
    pages = int(res.get("pages") or 0)
    wall = (time.perf_counter() - t0) * 1000.0
    win.textRegexResults.setPlainText(
        "Deleted %d %s on %d %s" % (
            n, "match" if n == 1 else "matches",
            pages, "page" if pages == 1 else "pages"))
    log("REGEX", "delete scope=selection pages=%d count=%d wall=%.0fms" % (
        pages, n, wall))
    for rec in res.get("log") or []:
        pg = int(rec.get("page") or 0) + 1
        if rec.get("error"):
            log("REGEX", "delete page=%d error=%s text=%r" % (pg, rec["error"], rec.get("text")))
            continue
        box = rec.get("box") or ()
        box_s = "[%.2f,%.2f,%.2f,%.2f]" % tuple(box) if len(box) == 4 else "[]"
        log("REGEX", "delete page=%d op=%s font=%s removed=%r kept=%r box=%s rewrite=TJ(%.3f) before=%r" % (
            pg, rec.get("op"), rec.get("font"), rec.get("removed"), rec.get("kept"),
            box_s, rec.get("tj") or 0, rec.get("before")))
    sync_text_actions(win)


# ---- Vector colors (flatten to black) -----------------------------------

def _keep_white(win):
    box = getattr(win, "checkToBlackKeepWhite", None)
    return True if box is None else box.isChecked()


def reset_toblack_state(win, inspect=False):
    """Drop applied flatten state when a new file is opened."""
    cancel_toblack_scan(win, reason="file changed")
    _cancel_shown_timer(win)
    win._color_shown_token = getattr(win, "_color_shown_token", 0) + 1
    win._color_by_analysis = False
    win._color_analysis_stopped = False
    win._color_analysis_failed = False
    win._toblack_applied = {}
    win._toblack_inspect = {}
    win._toblack_running = False
    win._toblack_gen = getattr(win, "_toblack_gen", 0)
    win._toblack_scan_state = "idle"
    win._toblack_scan_kind = None
    viewer = getattr(win, "viewer", None)
    if viewer is not None:
        viewer._toblack_patches = []
        viewer._toblack_patched = {}
    results = getattr(win, "textToBlackResults", None)
    if results is not None:
        results.clear()
    if inspect:
        refresh_toblack_inspect(win)
    else:
        sync_toblack_actions(win)


def cancel_toblack_scan(win, reason="cancelled"):
    """Stop the background color scan, if any. Late results are dropped by generation."""
    scan = getattr(win, "_toblack_scan", None)
    win._toblack_scan = None
    if scan is None:
        return False
    _refresh_color_activity(win, scan)
    scan.cancel()
    win._toblack_gen = getattr(win, "_toblack_gen", 0) + 1
    if getattr(win, "_toblack_scan_state", "") == "running":
        win._toblack_scan_state = "cancelled" if reason == "cancelled" else "idle"
        log("TOBLACK", "inspect %s after %d/%d pages" % (reason, scan.done, scan.total))
    _show_color_progress(win, None)
    return True


def _color_progress(win):
    """Status-bar progress bar and cancel button for the color scan (made once)."""
    w = getattr(win, "_color_progress_box", None)
    if w is not None:
        return w
    try:
        bar = win.statusBar()
    except Exception:
        return None
    box = QWidget(win)
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(2)
    prog = QProgressBar(box)
    prog.setTextVisible(True)
    prog.setFormat("Scanning colors %v/%m")
    prog.setMinimumWidth(200)
    prog.setMaximumHeight(18)
    btn = QToolButton(box)
    btn.setText("\u2715")
    btn.setAutoRaise(True)
    btn.setToolTip("Cancel the color scan")
    btn.clicked.connect(lambda: (stop_color_scan(win), sync_toblack_actions(win)))
    lay.addWidget(prog)
    lay.addWidget(btn)
    bar.addPermanentWidget(box)
    box.setVisible(False)
    box.progress = prog
    box.cancel = btn
    win._color_progress_box = box
    win.colorScanProgress = prog
    win.btnColorScanCancel = btn
    return box


def _show_color_progress(win, done_total):
    box = _color_progress(win) if done_total is not None else getattr(win, "_color_progress_box", None)
    if box is None:
        return
    if done_total is None:
        box.setVisible(False)
        return
    done, total = done_total
    box.progress.setMaximum(max(1, int(total)))
    box.progress.setValue(int(done))
    box.setVisible(True)


WHOLE_KINDS = ("all", "analysis")   # whole-file scans: Scan colors, Analyze all


def _scan_kind(win):
    return getattr(win, "_toblack_scan_kind", None)


def _whole_scan_running(win):
    return (getattr(win, "_toblack_scan", None) is not None
            and getattr(win, "_toblack_scan_state", "") == "running"
            and _scan_kind(win) in WHOLE_KINDS)


def _known_pages(win):
    info = getattr(win, "_toblack_inspect", None)
    return set(int(k) for k in info) if isinstance(info, dict) else set()


def _page_count(win):
    try:
        return int(win.viewer.numPages()) if _has_file(win) else 0
    except Exception:
        return 0


def _current_page(win):
    try:
        return int(win.viewer.currentPageIndex or 0)
    except Exception:
        return 0


def _all_pages_known(win):
    n = _page_count(win)
    return n > 0 and len(_known_pages(win) & set(range(n))) >= n


def refresh_toblack_inspect(win, pages=None):
    """Count remaining color ops in the background, on the document the preview shows.

    pages=None scans every page not checked yet (the Scan colors button);
    otherwise only those pages become unknown and are rescanned. Recorded
    flatten edits are replayed in the scan, so the counts match the preview.
    Never blocks the window.
    """
    cancel_toblack_scan(win, reason="restarted")
    win._toblack_gen = getattr(win, "_toblack_gen", 0) + 1
    win._toblack_override = set()
    if not _has_file(win):
        win._toblack_inspect = {}
        win._toblack_scan_state = "idle"
        win._toblack_scan_kind = None
        sync_toblack_actions(win)
        return None
    count = _page_count(win)
    info = getattr(win, "_toblack_inspect", None)
    if pages is None or not isinstance(info, dict):
        if pages is None and isinstance(info, dict):
            # Resume: keep what is known and scan only the rest.
            todo = [i for i in range(count) if i not in info]
        else:
            win._toblack_inspect = {}
            todo = None
        kind = "all"
        win._color_by_analysis = False
    else:
        pages = [int(p) for p in pages if 0 <= int(p) < count]
        for p in pages:
            info.pop(p, None)
        todo = pages
        kind = "page"
    if todo is not None and not todo:
        if kind == "all" and _all_pages_known(win):
            win._toblack_scan_state = "done"
        sync_toblack_actions(win)
        return None
    return _start_color_scan(win, todo, kind)


def _start_color_scan(win, pages, kind):
    viewer = win.viewer
    count = _page_count(win)
    keep = _keep_white(win)
    from krop.colorscan import ColorScan
    gen = win._toblack_gen
    focus = _current_page(win)
    patches = list(getattr(viewer, "_toblack_patches", None) or [])
    # A single page is quickest on this job's own thread.
    workers = 1 if kind in ("page", "shown") else None
    scan = ColorScan(gen, win.fileName, count, keep_white=keep, focus=focus,
                     pages=pages, patches=patches, workers=workers)
    scan.chunk_done.connect(lambda g, res: _on_color_chunk(win, g, res))
    scan.activity_changed.connect(lambda g: _refresh_color_activity(win, scan))
    scan.progress.connect(lambda g, d, t: _on_color_progress(win, g, d, t))
    scan.finished.connect(lambda g, c, e: _on_color_finished(win, g, c, e))
    win._toblack_scan = scan
    win._toblack_scan_state = "running"
    win._toblack_scan_kind = kind
    log("TOBLACK", "inspect start kind=%s pages=%d of %d keep_white=%s patches=%d" % (
        kind, scan.total, count, keep, len(patches)))
    if kind == "all":
        _show_color_progress(win, _whole_progress(win))
    sync_toblack_actions(win)
    scan.start()
    return scan


# ---- Shown page: check colors shortly after the page is drawn -------------

SHOWN_DELAY_MS = 300   # debounce fast paging


def _cancel_shown_timer(win):
    t = getattr(win, "_color_shown_timer", None)
    if t is not None:
        t.stop()


def schedule_shown_page_check(win):
    """A page was shown in the main viewer: check its colors soon, in the
    background. Called after the page is drawn; never blocks drawing. Fast
    paging restarts the timer, so only the page the user stops on is checked.
    Bulk walks over pages (ReTrim on all pages, skip regions, recovered crops)
    set viewer._suspend_analysis_follow and are ignored here; trim-all checks
    its pages explicitly (check_trim_pages)."""
    try:
        viewer = getattr(win, "viewer", None)
        if viewer is not None and getattr(viewer, "_suspend_analysis_follow", False):
            return None
        win._color_shown_token = getattr(win, "_color_shown_token", 0) + 1
        timer = getattr(win, "_color_shown_timer", None)
        if timer is None:
            timer = QTimer(win)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: _shown_page_timer(win))
            win._color_shown_timer = timer
        timer.start(SHOWN_DELAY_MS)
    except Exception:
        return None


def _shown_page_timer(win):
    token = getattr(win, "_color_shown_token", 0)
    try:
        check_shown_page(win, token)
    except Exception:
        pass


def _scan_running(win):
    scan = getattr(win, "_toblack_scan", None)
    return scan if scan is not None and getattr(win, "_toblack_scan_state", "") == "running" else None


def check_shown_page(win, token=None):
    """Check the page now shown, unless it is known or another scan covers it."""
    if token is not None and token != getattr(win, "_color_shown_token", 0):
        return None                      # a newer page was shown
    viewer = getattr(win, "viewer", None)
    if viewer is None or not _has_file(win) or viewer.isEmpty():
        return None
    if getattr(viewer, "_suspend_analysis_follow", False):
        return None
    if getattr(win, "_toblack_running", False):
        return None
    idx = _current_page(win)
    if idx in _known_pages(win):
        return None
    scan = _scan_running(win)
    if scan is not None:
        if _scan_kind(win) in WHOLE_KINDS:
            return None                  # the whole-file scan covers it
        if idx in (getattr(scan, "_pages", None) or []):
            return None
        if _scan_kind(win) == "page":
            return None                  # the Advanced tab asked for a page; let it finish
    # Replace a shown-page check of a page that is no longer shown.
    cancel_toblack_scan(win, reason="restarted")
    win._toblack_gen = getattr(win, "_toblack_gen", 0) + 1
    return _start_color_scan(win, [idx], "shown")


# ---- Analyze all: color checks are part of the analysis run ---------------

def _analysis_panel(win):
    return getattr(win, "analysisPanel", None)


def _refresh_color_activity(win, scan=None):
    panel = _analysis_panel(win)
    fn = getattr(panel, "_poll_activity", None)
    if fn is not None:
        try:
            fn()
        except RuntimeError:
            pass


def color_activity(win):
    """0-based pages being color-checked now, and pages Analyze all still needs to check."""
    active = set(getattr(win, "_trim_color_active", None) or ())
    scan = _scan_running(win)
    if scan is not None and hasattr(scan, "active_pages"):
        try:
            active.update(scan.active_pages())
        except RuntimeError:
            pass
    return active


def _notify_analysis(win):
    panel = _analysis_panel(win)
    fn = getattr(panel, "color_scan_changed", None)
    if fn is not None:
        try:
            fn()
        except Exception:
            pass


def analysis_colors_pending(win):
    """True while an Analyze all run still waits for color checks."""
    if not _has_file(win) or _all_pages_known(win):
        return False
    if getattr(win, "_color_analysis_failed", False):
        return False
    return True


def analysis_color_start(win):
    """Analyze all started or resumed: check colors of every page not checked yet.

    Results are shared with the Flatten to black controls (_toblack_inspect).
    The color scan reads the file the preview shows (win.fileName, the
    recovered full-page copy when crops were recovered) plus recorded flatten
    patches, not the analysis source.
    """
    try:
        if not _has_file(win):
            return None
        win._color_analysis_stopped = False
        if _all_pages_known(win):
            return None
        scan = _scan_running(win)
        if scan is not None and _scan_kind(win) in WHOLE_KINDS:
            win._color_by_analysis = True
            return scan
        refresh_toblack_inspect(win)          # resumes: only unknown pages
        if _scan_running(win) is not None:
            win._toblack_scan_kind = "analysis"
            win._color_by_analysis = True
            _show_color_progress(win, None)   # Analyze all shows the progress
            sync_toblack_actions(win)
        return getattr(win, "_toblack_scan", None)
    except Exception:
        return None


def analysis_color_stop(win):
    """Analyze all was stopped: stop its color checks too, keeping results."""
    try:
        if getattr(win, "_color_by_analysis", False) and _scan_running(win) is not None \
                and _scan_kind(win) == "analysis":
            stop_color_scan(win)
        win._color_by_analysis = False
        win._color_analysis_stopped = True
        sync_toblack_actions(win)
    except Exception:
        pass


def analysis_color_ensure(win):
    """Analysis pages are done: make sure the color checks run (unless stopped)."""
    if not analysis_colors_pending(win) or getattr(win, "_color_analysis_stopped", False):
        return None
    if _scan_running(win) is not None and _scan_kind(win) in WHOLE_KINDS:
        return None
    return analysis_color_start(win)


# ---- Trim on all pages: check every page the trim visits -------------------

def trim_colors_begin(win):
    win._trim_color_pages = set()
    win._trim_color_depth = getattr(win, "_trim_color_depth", 0) + 1


def trim_colors_note(win, pages):
    s = getattr(win, "_trim_color_pages", None)
    if isinstance(s, set):
        try:
            s.update(int(p) for p in pages)
        except Exception:
            pass


def trim_colors_end(win):
    """Trim finished (or was cancelled): check every visited page not known yet,
    and wait for it, so the results are in when the trim is reported finished.
    Results already known are reused; results done are kept."""
    depth = getattr(win, "_trim_color_depth", 0) - 1
    win._trim_color_depth = max(0, depth)
    if depth > 0:
        return
    pages = getattr(win, "_trim_color_pages", None)
    win._trim_color_pages = None
    if not pages or not _has_file(win):
        return
    check_trim_pages(win, sorted(pages))


def check_trim_pages(win, pages):
    n = _page_count(win)
    todo = [p for p in pages if 0 <= p < n and p not in _known_pages(win)]
    if not todo:
        return
    t0 = time.perf_counter()
    scan = _scan_running(win)
    if scan is not None and _scan_kind(win) in WHOLE_KINDS:
        # A whole-file scan is running: let it do these pages, wait for them.
        app = QApplication.instance()
        while todo and _scan_running(win) is scan:
            if app is not None:
                app.processEvents()
            scan.wait(0.02)
            todo = [p for p in todo if p not in _known_pages(win)]
        if not todo:
            log("TOBLACK", "trim pages checked by running scan time=%.0fms" % (
                (time.perf_counter() - t0) * 1000.0))
            return
    try:
        from krop.workpool import color_scan_pages
        viewer = win.viewer
        patches = list(getattr(viewer, "_toblack_patches", None) or [])
        keep = _keep_white(win)
        res = {}
        try:
            for k in range(0, len(todo), 8):
                win._trim_color_active = set(todo[k:k + 8])
                _refresh_color_activity(win)
                panel = _analysis_panel(win)
                if panel is not None and panel.isVisible():
                    # Paint without processing other events in the middle of a trim.
                    panel.tree.viewport().repaint()
                res.update(color_scan_pages(win.fileName, todo[k:k + 8], keep_white=keep,
                                            patches=patches))
        finally:
            win._trim_color_active = set()
            _refresh_color_activity(win)
    except Exception:
        import traceback
        log("TOBLACK", "trim color check failed: %s" % traceback.format_exc().rstrip().splitlines()[-1])
        return
    info = getattr(win, "_toblack_inspect", None)
    if not isinstance(info, dict):
        info = win._toblack_inspect = {}
    skip = getattr(win, "_toblack_override", None) or set()
    for idx, v in res.items():
        if int(idx) not in skip and int(idx) not in info:
            info[int(idx)] = int(v or 0)
    if _all_pages_known(win) and _scan_running(win) is None:
        win._toblack_scan_state = "done"
    log("TOBLACK", "trim color check pages=%d known=%d of %d time=%.0fms" % (
        len(todo), len(_known_pages(win)), n, (time.perf_counter() - t0) * 1000.0))
    sync_toblack_actions(win)
    _notify_analysis(win)


def _whole_progress(win):
    n = _page_count(win)
    known = len(_known_pages(win) & set(range(n)))
    return (known, max(1, n))


def advanced_tab_shown(win):
    """True when the Advanced tab is the current settings tab."""
    try:
        tabs = win.ui.tabWidget
        adv = win.ui.tabAdvanced
    except Exception:
        return False
    cur = tabs.currentWidget()
    if cur is None or adv is None:
        return False
    w = adv
    while w is not None:
        if w is cur:
            return True
        w = w.parentWidget()
    return False


def follow_color_page(win):
    """Check only the current page while the Advanced tab is showing.

    Called on file load, tab changes and page changes. Does nothing while a
    whole-file scan runs (that scan already puts the current page first).
    """
    try:
        if not _has_file(win) or not advanced_tab_shown(win):
            return None
        if getattr(win, "_toblack_running", False):
            return None
        idx = _current_page(win)
        if idx in _known_pages(win):
            return None
        scan = getattr(win, "_toblack_scan", None)
        if scan is not None and getattr(win, "_toblack_scan_state", "") == "running":
            if _scan_kind(win) in WHOLE_KINDS:
                return None
            if idx in (getattr(scan, "_pages", None) or []):
                return None
        # Replace a single-page check of a page that is no longer shown.
        cancel_toblack_scan(win, reason="restarted")
        win._toblack_gen = getattr(win, "_toblack_gen", 0) + 1
        return _start_color_scan(win, [idx], "page")
    except Exception:
        return None


def toggle_color_scan(win):
    """Scan colors button: start or resume the whole-file scan, or stop it."""
    if _whole_scan_running(win):
        stop_color_scan(win)
    elif _has_file(win):
        refresh_toblack_inspect(win)
    sync_toblack_actions(win)


def stop_color_scan(win):
    """Stop the running color scan and keep every page checked so far."""
    kind = _scan_kind(win)
    if cancel_toblack_scan(win, reason="cancelled"):
        if kind == "page":
            # A single-page check stopped early is not a stopped whole-file scan.
            win._toblack_scan_state = "idle"
        win._toblack_scan_kind = None
        return True
    return False


def _on_color_chunk(win, gen, res):
    if gen != getattr(win, "_toblack_gen", None):
        return
    current = getattr(win, "_toblack_scan", None)
    if current is not None and hasattr(current, "_mark_active"):
        # Cleared without a nested refresh; the panel is refreshed below.
        with current._lock:
            current._active_pages.difference_update(int(i) for i in (res or {}))
    info = getattr(win, "_toblack_inspect", None)
    if not isinstance(info, dict):
        info = win._toblack_inspect = {}
    skip = getattr(win, "_toblack_override", None) or set()
    for idx, n in (res or {}).items():
        if int(idx) not in skip:
            info[int(idx)] = int(n or 0)
    if _scan_kind(win) == "all":
        _show_color_progress(win, _whole_progress(win))
    sync_toblack_actions(win)
    if _scan_kind(win) == "analysis":
        _notify_analysis(win)
    else:
        _refresh_color_activity(win)


def _on_color_progress(win, gen, done, total):
    if gen != getattr(win, "_toblack_gen", None):
        return
    if _scan_kind(win) == "all":
        _show_color_progress(win, _whole_progress(win))


def _on_color_finished(win, gen, cancelled, error):
    if gen != getattr(win, "_toblack_gen", None):
        return
    scan = getattr(win, "_toblack_scan", None)
    kind = _scan_kind(win)
    win._toblack_scan = None
    _show_color_progress(win, None)
    ms = (time.perf_counter() - scan.t0) * 1000.0 if scan is not None and scan.t0 else 0.0
    if error:
        win._toblack_scan_state = "failed"
        if kind in WHOLE_KINDS:
            win._color_analysis_failed = True
        log("TOBLACK", "inspect failed: %s" % str(error).rstrip().splitlines()[-1])
    elif cancelled:
        win._toblack_scan_state = "cancelled" if kind in WHOLE_KINDS else "idle"
    elif _all_pages_known(win):
        win._toblack_scan_state = "done"
        info = getattr(win, "_toblack_inspect", None) or {}
        colored = sum(1 for v in info.values() if v)
        log("TOBLACK", "inspect done pages=%d colored=%d time=%.0fms" % (
            _page_count(win), colored, ms))
    else:
        win._toblack_scan_state = "idle"
        log("TOBLACK", "inspect page done kind=%s known=%d of %d time=%.0fms" % (
            kind, len(_known_pages(win)), _page_count(win), ms))
    if kind in WHOLE_KINDS:
        win._color_by_analysis = False
    win._toblack_scan_kind = None
    sync_toblack_actions(win)
    _notify_analysis(win)
    if not error and kind != "shown":
        follow_color_page(win)


def toblack_scan_running(win):
    return getattr(win, "_toblack_scan_state", "") == "running"


def _page_has_color(win, idx):
    """True or False once the page is scanned, None while it is not known yet."""
    info = getattr(win, "_toblack_inspect", None)
    if info is None:
        return False
    if idx in info:
        return int(info.get(idx, 0) or 0) > 0
    if _all_pages_known(win):
        return False
    return None


def _any_color(win):
    """True as soon as a checked page has color, False once every page is
    checked and none has, None while that is not known yet."""
    info = getattr(win, "_toblack_inspect", None)
    if info is None:
        return False
    if any(int(v or 0) > 0 for v in info.values()):
        return True
    if _all_pages_known(win):
        return False
    return None


def _sync_color_scan_button(win, has_file):
    btn = getattr(win, "btnColorScan", None)
    if btn is None:
        return
    if _whole_scan_running(win):
        known, n = _whole_progress(win)
        btn.setText("Stop  %d/%d" % (known, n))
        btn.setToolTip(SCAN_TIP_RUNNING)
        fraction = min(1.0, float(known) / float(n)) if n else 0.0
        edge = "%.4f" % fraction
        # Same translucent fill as the Analyze all button.
        fill = "rgba(66, 133, 244, 80)"
        btn.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
            "stop:0 %s, stop:%s %s, "
            "stop:%s palette(button), stop:1 palette(button)); }" % (fill, edge, fill, edge))
        btn.setEnabled(True)
        return
    btn.setStyleSheet("")
    known = len(_known_pages(win))
    if not has_file:
        btn.setText("Scan colors")
        btn.setToolTip(SCAN_TIP_NO_FILE)
        btn.setEnabled(False)
    elif _all_pages_known(win):
        btn.setText("Scan colors")
        btn.setToolTip(SCAN_TIP_DONE)
        btn.setEnabled(False)
    else:
        n = _page_count(win)
        btn.setText("Scan colors")
        if known:
            btn.setToolTip("Resume the color scan: %d of %d pages are checked; only the "
                           "rest are scanned. %s" % (known, n, SCAN_TIP_IDLE))
        else:
            btn.setToolTip(SCAN_TIP_IDLE)
        btn.setEnabled(True)


def sync_toblack_actions(win):
    """Grey out flatten buttons when there is nothing to flatten, and say why."""
    page_btn = getattr(win, "btnToBlackPage", None)
    all_btn = getattr(win, "btnToBlackAll", None)
    hint = getattr(win, "labelToBlackHint", None)
    if page_btn is None or all_btn is None:
        return
    running = bool(getattr(win, "_toblack_running", False))
    has_file = _has_file(win)
    idx = _current_page(win) if has_file else 0
    page_known = _page_has_color(win, idx) if has_file else False
    all_known = _any_color(win) if has_file else False
    can_page = bool((not running) and has_file and page_known)
    can_all = bool((not running) and has_file and all_known)
    scan_state = getattr(win, "_toblack_scan_state", "idle")
    scan = getattr(win, "_toblack_scan", None)
    if scan is not None and has_file:
        scan.set_focus(idx)
    n = _page_count(win) if has_file else 0
    checked = len(_known_pages(win) & set(range(n))) if has_file else 0
    partial = bool(has_file and n and checked < n)
    _sync_color_scan_button(win, has_file)
    waiting = None
    if has_file and not running and (all_known is None or page_known is None):
        if scan_state == "running" and scan is not None:
            if _scan_kind(win) == "all":
                waiting = HINT_TOBLACK_SCANNING % (checked, n)
            else:
                waiting = HINT_TOBLACK_PAGE_SCANNING
            if page_known is None and _scan_kind(win) == "all":
                waiting += " This page is not scanned yet."
        elif scan_state == "failed":
            waiting = HINT_TOBLACK_FAILED
        elif scan_state == "cancelled":
            waiting = HINT_TOBLACK_CANCELLED
        else:
            waiting = HINT_TOBLACK_NOT_SCANNED
    partial_hint = None
    if can_all and partial:
        partial_hint = HINT_TOBLACK_PARTIAL % (checked, n)
    page_btn.setEnabled(can_page)
    all_btn.setEnabled(can_all)
    this_tip = getattr(win, "_toblack_this_tip", "") or page_btn.toolTip()
    all_tip = getattr(win, "_toblack_all_tip", "") or all_btn.toolTip()
    if partial_hint:
        all_tip = all_tip + " " + partial_hint
    if running:
        why = HINT_TOBLACK_RUNNING
        page_btn.setToolTip(why)
        all_btn.setToolTip(why)
    elif not has_file:
        page_btn.setToolTip(HINT_TOBLACK_NO_FILE)
        all_btn.setToolTip(HINT_TOBLACK_NO_FILE)
    elif waiting and not can_all:
        page_btn.setToolTip(this_tip if can_page else (
            waiting if page_known is None else HINT_TOBLACK_NO_PAGE))
        all_btn.setToolTip(waiting)
    else:
        page_btn.setToolTip(this_tip if can_page else (
            HINT_TOBLACK_NO_PAGE if page_known is False else (waiting or HINT_TOBLACK_NO_PAGE)))
        if can_all:
            all_btn.setToolTip(all_tip)
        elif all_known is None:
            all_btn.setToolTip(waiting or HINT_TOBLACK_NOT_SCANNED)
        else:
            all_btn.setToolTip(HINT_TOBLACK_NONE)
    if hint is not None:
        if running:
            hint.clear()
            hint.setVisible(False)
        elif not has_file:
            hint.setText(HINT_TOBLACK_NO_FILE)
            hint.setVisible(True)
        elif partial_hint:
            hint.setText(partial_hint)
            hint.setVisible(True)
        elif waiting and not can_all:
            hint.setText(waiting)
            hint.setVisible(True)
        elif not can_all and all_known is False:
            hint.setText(HINT_TOBLACK_NONE)
            hint.setVisible(True)
        elif not can_page and page_known is False:
            hint.setText(HINT_TOBLACK_NO_PAGE)
            hint.setVisible(True)
        else:
            hint.clear()
            hint.setVisible(False)


def _on_toblack_keep_white_changed(win):
    s = _settings()
    # Keep white changes what counts as color: forget earlier results, then
    # check the current page again if the Advanced tab is showing.
    cancel_toblack_scan(win, reason="restarted")
    win._toblack_inspect = {}
    win._toblack_override = set()
    win._toblack_scan_state = "idle"
    win._toblack_scan_kind = None
    win._color_analysis_failed = False
    sync_toblack_actions(win)
    # Keep white changed after Analyze all finished: the run is no longer
    # complete until the colors are checked again. Scan colors (and Analyze
    # all, re-enabled for this) can recheck every page.
    panel = _analysis_panel(win)
    if panel is not None and getattr(panel, "_manual_done", False):
        panel._manual_done = False
        panel._manual_button_text = None
        if getattr(panel, "_manual_started", False):
            panel._update_manual_button(force=True)
    follow_color_page(win)
    schedule_shown_page_check(win)
    if panel is not None and getattr(panel, "_manual_running", False):
        analysis_color_start(win)


def format_toblack_results(scope, by_page, totals, skipped, wall_ms):
    """Plain-text summary of a Flatten this page / all pages run."""
    n = len(by_page or [])
    scope_label = "this page" if scope == "page" else "all pages"
    noun = "page" if n == 1 else "pages"
    ops = int((totals or {}).get("changed") or 0)
    lines = ["Flattened %d %s (%s), %d ops in %.0f ms" % (
        n, noun, scope_label, ops, float(wall_ms or 0))]
    tot_f = tot_s = 0
    for idx in sorted(by_page or []):
        st = by_page[idx]
        f = int(st.get("fill") or 0)
        s = int(st.get("stroke") or 0)
        tot_f += f
        tot_s += s
        lines.append("page %d  ops=%s  fill=%s  stroke=%s  %.0fms" % (
            idx + 1, int(st.get("changed") or 0), f, s, float(st.get("ms") or 0)))
    if by_page:
        lines.append("total  ops=%s  fill=%s  stroke=%s" % (ops, tot_f, tot_s))
    nskip = len(skipped or [])
    if nskip:
        skip_noun = "page" if nskip == 1 else "pages"
        lines.append("skipped %d %s (no colored vector ops)" % (nskip, skip_noun))
    return "\n".join(lines)


def run_toblack_action(win, scope):
    """Flatten this page or all pages in the in-memory document the preview shows."""
    if getattr(win, "_toblack_running", False):
        return
    page_btn = getattr(win, "btnToBlackPage", None)
    if scope == "page" and page_btn is not None and not page_btn.isEnabled():
        return
    all_btn = getattr(win, "btnToBlackAll", None)
    if scope != "page" and all_btn is not None and not all_btn.isEnabled():
        return
    if not _has_file(win):
        sync_toblack_actions(win)
        return
    viewer = win.viewer
    doc = getattr(viewer, "_pdfdoc", None)
    if doc is None:
        return
    keep = _keep_white(win)
    if scope == "page":
        pages = [int(viewer.currentPageIndex or 0)]
    else:
        pages = [i for i in range(viewer.numPages()) if _page_has_color(win, i)]
        if not pages:
            pages = list(range(viewer.numPages()))
    win._toblack_running = True
    sync_toblack_actions(win)
    t0 = time.perf_counter()
    try:
        from krop.toblack import apply_flatten_to_doc, reports_by_page, apply_patches
        reports, tot, patches = apply_flatten_to_doc(doc, pages=pages, keep_white=keep)
        existing = list(getattr(viewer, "_toblack_patches", None) or [])
        existing.extend(patches)
        viewer._toblack_patches = existing
        viewer._toblack_patched = {id(doc): len(existing)}
        preview = getattr(viewer, "_preview_doc", None)
        if preview is not None:
            apply_patches(preview, existing)
            viewer._toblack_patched[id(preview)] = len(existing)
        if viewer._images:
            if scope == "page":
                idx = pages[0]
                if 0 <= idx < len(viewer._images):
                    viewer._images[idx] = None
            else:
                viewer._images = [None for _ in viewer._images]
        by_page = reports_by_page(reports)
        wall = (time.perf_counter() - t0) * 1000.0
        shown = {}
        skipped = []
        for i in pages:
            st = by_page.get(i)
            if st and st.get("changed"):
                st = dict(st)
                st["ms"] = wall
                shown[i] = st
                win._toblack_applied[i] = keep
            else:
                skipped.append(i)
        text = format_toblack_results(scope, shown, tot, skipped, wall)
        win.textToBlackResults.setPlainText(text)
        log("TOBLACK", "action scope=%s pages=%d ops=%d wall=%.0fms" % (
            "page" if scope == "page" else "all",
            len(shown), int(tot.get("changed") or 0), wall))
        viewer.setCurrentPageIndex(viewer.currentPageIndex)
        viewer.update()
        if hasattr(win, "_updatePreview"):
            try:
                win._updatePreview()
            except Exception:
                pass
        # Flattening with this Keep white setting leaves nothing for the same
        # setting to change on these pages, so no rescan (and no wait) is needed.
        info = getattr(win, "_toblack_inspect", None)
        if isinstance(info, dict):
            for i in pages:
                info[i] = 0
        override = getattr(win, "_toblack_override", None)
        if override is None:
            override = win._toblack_override = set()
        override.update(pages)
    except Exception as err:
        import traceback
        log("ERROR", "TOBLACK action failed: %s" % traceback.format_exc().rstrip())
        win.textToBlackResults.setPlainText("Flatten failed: %s" % err)
        win.showWarning(win.tr("Colors were not flattened"),
                        win.tr("Vector colors could not be flattened: %s") % err)
    finally:
        win._toblack_running = False
        sync_toblack_actions(win)


def apply_at_save(win, output_path, source_pages=None):
    """Apply already-previewed text redaction and flatten-to-black to the saved file.

    output_path is the file kroppy wrote, never the source. Flatten is applied
    only to the pages the user flattened, mapped onto the pages that were saved.
    Failures are logged and shown; the saved file is left as it was before that step.
    """
    ops = list(getattr(win, "_text_regex_applied", None) or [])
    pending = getattr(win, "_text_delete_pending", None)
    # Immediate delete stores applied ops and clears pending. A leftover
    # queued delete is applied only if it was not already applied.
    if pending and not ops:
        ops.append(dict(pending))
    if ops:
        try:
            from krop.regexstrip import redact_file
            total_areas = 0
            total_pages = 0
            for op in ops:
                pages = op.get("pages") or None
                if source_pages is not None and pages:
                    out_pages = []
                    for out_i, src_i in enumerate(source_pages):
                        if src_i in pages:
                            out_pages.append(out_i)
                    pages = out_pages
                res = redact_file(output_path, op["pattern"],
                                  ignore_case=op["ignore_case"],
                                  whole_line=op["whole_line"], pages=pages)
                total_areas += int(res["areas"])
                total_pages += int(res["pages"])
                log("REGEX", "delete save pattern=%r mode=%s areas=%d pages=%d time=%.0fms" % (
                    op["pattern"], _mode_label(op["whole_line"]),
                    res["areas"], res["pages"], res["ms"]))
            win.textRegexResults.appendPlainText(
                "Saved with %d area(s) removed on %d page(s)." % (total_areas, total_pages))
        except Exception as err:
            import traceback
            log("ERROR", "REGEX delete failed: %s" % traceback.format_exc().rstrip())
            win.showWarning(win.tr("Text was not removed"),
                            win.tr("The matching text could not be removed from the saved "
                                   "file, so it may still contain it: %s") % err)
    applied = getattr(win, "_toblack_applied", None) or {}
    if not applied:
        return
    if source_pages is None:
        out_for = {src: src for src in applied}
    else:
        out_for = {}
        for out_i, src_i in enumerate(source_pages):
            if src_i in applied:
                out_for[src_i] = out_i
    groups = {}
    for src_i, keep in applied.items():
        if src_i not in out_for:
            continue
        groups.setdefault(bool(keep), []).append(out_for[src_i])
    if not groups:
        return
    try:
        from krop.toblack import flatten_file
        bits = []
        for keep, out_pages in groups.items():
            res = flatten_file(output_path, keep_white=keep, pages=out_pages)
            bits.append(res["summary"])
            log("TOBLACK", "save keep_white=%s pages=%s %s time=%.0fms" % (
                keep, ",".join(str(i + 1) for i in out_pages), res["summary"], res["ms"]))
        results = getattr(win, "textToBlackResults", None)
        if results is not None and bits:
            results.appendPlainText("Saved: " + " | ".join(bits))
    except Exception as err:
        import traceback
        log("ERROR", "TOBLACK save failed: %s" % traceback.format_exc().rstrip())
        results = getattr(win, "textToBlackResults", None)
        if results is not None:
            results.appendPlainText("Save: flatten failed (%s)" % err)
        win.showWarning(win.tr("Colors were not flattened"),
                        win.tr("Vector colors could not be flattened in the saved file: %s") % err)
