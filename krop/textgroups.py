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
        "and then act on it. Find only selects: nothing is changed until you press "
        "an action button and then Save. The source file is never changed."))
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
        "Remove the selected text for real (not just hide it) from the file you "
        "Save, as pdf-regex-strip does. Images and line art are left alone. "
        "The source file is never changed. Change or clear the regex to cancel.")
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
        "DeviceGray black when you Save, as pdf-to-black does. Images are not "
        "changed."))
    vform = QFormLayout(vgroup)
    vform.setFieldGrowthPolicy(grow)
    win.checkToBlack = QCheckBox(_tr(win, "Flatten vector colors to black when saving"), vgroup)
    win.checkToBlack.setObjectName("toBlackEnabled")
    win.checkToBlack.setToolTip(_tr(win,
        "When on, Save rewrites colored vector fills and strokes in the saved "
        "file to black. Off by default. The source file is never changed."))
    win.checkToBlack.setChecked(
        str(_settings().value("ToBlack/Enabled", "false")).lower() == "true")
    vform.addRow(win.checkToBlack)
    win.checkToBlackKeepWhite = QCheckBox(_tr(win, "Keep white and near-white"), vgroup)
    win.checkToBlackKeepWhite.setObjectName("toBlackKeepWhite")
    win.checkToBlackKeepWhite.setToolTip(_tr(win,
        "On (default): white and near-white fills stay white, so knockouts and "
        "paper-colored backgrounds are not blackened. Off: every color, "
        "including white, becomes black."))
    win.checkToBlackKeepWhite.setChecked(
        str(_settings().value("ToBlack/KeepWhite", "true")).lower() == "true")
    vform.addRow(win.checkToBlackKeepWhite)
    win.labelToBlackSummary = QLabel(vgroup)
    win.labelToBlackSummary.setObjectName("toBlackSummary")
    win.labelToBlackSummary.setWordWrap(True)
    win.labelToBlackSummary.setToolTip(_tr(win,
        "What the last Save changed, or a reminder that this is applied at Save."))
    vform.addRow(win.labelToBlackSummary)
    win._text_tip_widgets.extend([
        vgroup, win.checkToBlack, win.checkToBlackKeepWhite, win.labelToBlackSummary])
    win.checkToBlack.toggled.connect(lambda *_a: _on_toblack_changed(win))
    win.checkToBlackKeepWhite.toggled.connect(lambda *_a: _on_toblack_changed(win))
    _sync_toblack(win)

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
    clear_selection(win, "file changed")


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
        res = find_matches(win.fileName, pattern, ignore_case=ignore, whole_line=whole)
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
    sync_text_actions(win)


def run_action(win, action_id):
    for action in win._text_actions:
        if action["id"] == action_id and action["button"].isEnabled():
            action["run"]()
            return


def run_delete(win):
    """Queue a real redaction of the selection; it is applied at Save."""
    sel = win._text_selection
    if not sel or not sel.get("count"):
        return
    win._text_delete_pending = dict(sel)
    n = sel["count"]
    pages = len(sel["pages"])
    win.textRegexResults.appendPlainText(
        "Delete queued: %d %s on %d %s will be removed when you Save. "
        "Change or clear the regex to cancel." % (
            n, "match" if n == 1 else "matches", pages, "page" if pages == 1 else "pages"))
    log("REGEX", "delete queued pattern=%r mode=%s matches=%d pages=%d" % (
        sel["pattern"], _mode_label(sel["whole_line"]), n, pages))
    sync_text_actions(win)


# ---- Save ---------------------------------------------------------------

def _toblack_options(win):
    return win.checkToBlack.isChecked(), win.checkToBlackKeepWhite.isChecked()


def _on_toblack_changed(win):
    on, keep = _toblack_options(win)
    s = _settings()
    s.setValue("ToBlack/Enabled", "true" if on else "false")
    s.setValue("ToBlack/KeepWhite", "true" if keep else "false")
    _sync_toblack(win)


def _sync_toblack(win):
    win.checkToBlackKeepWhite.setEnabled(win.checkToBlack.isChecked())
    if win.checkToBlack.isChecked():
        win.labelToBlackSummary.setText("Applied when you Save.")
    else:
        win.labelToBlackSummary.setText("Off. Turn on to flatten colors when you Save.")


def apply_at_save(win, output_path):
    """Apply a queued delete and the black flatten to the file just saved.

    output_path is the file kroppy wrote, never the source. Failures are
    logged and shown; the saved file is left as it was before that step.
    """
    pending = getattr(win, "_text_delete_pending", None)
    if pending:
        try:
            from krop.regexstrip import redact_file
            res = redact_file(output_path, pending["pattern"],
                              ignore_case=pending["ignore_case"],
                              whole_line=pending["whole_line"])
            log("REGEX", "delete pattern=%r mode=%s areas=%d pages=%d time=%.0fms" % (
                pending["pattern"], _mode_label(pending["whole_line"]),
                res["areas"], res["pages"], res["ms"]))
            win.textRegexResults.appendPlainText(
                "Saved with %d area(s) removed on %d page(s)." % (res["areas"], res["pages"]))
        except Exception as err:
            import traceback
            log("ERROR", "REGEX delete failed: %s" % traceback.format_exc().rstrip())
            win.showWarning(win.tr("Text was not removed"),
                            win.tr("The matching text could not be removed from the saved "
                                   "file, so it may still contain it: %s") % err)
    on, keep = _toblack_options(win)
    if on:
        try:
            from krop.toblack import flatten_file
            res = flatten_file(output_path, keep_white=keep)
            summary = res["summary"]
            win.labelToBlackSummary.setText("Last save: %s" % summary)
            log("TOBLACK", "keep_white=%s %s time=%.0fms" % (keep, summary, res["ms"]))
        except Exception as err:
            import traceback
            log("ERROR", "TOBLACK failed: %s" % traceback.format_exc().rstrip())
            win.labelToBlackSummary.setText("Last save: flatten failed (%s)" % err)
            win.showWarning(win.tr("Colors were not flattened"),
                            win.tr("Vector colors could not be flattened in the saved file: %s") % err)
