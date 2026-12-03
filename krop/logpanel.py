# -*- coding: utf-8 -*-
"""Dockable live viewer for kroppy's run log.

Lines are received through the in-process activity-log listener, not by
tailing the log file, so a busy analysis run is not slowed by file watches.
Arrivals are queued and flushed to the view in batches on a short timer.
"""
from collections import deque

from krop.qt import *

MAX_LOG_LINES = 5000
_FLUSH_MS = 75


def _mono_font():
    font = QFont()
    try:
        hint = QFont.StyleHint.Monospace
    except AttributeError:
        hint = QFont.Monospace
    font.setStyleHint(hint)
    font.setFixedPitch(True)
    return font


class LogPanel(QDockWidget):
    """A bottom dock that shows the run log as it is written."""

    _flush_requested = pyqtSignal()


    def __init__(self, parent=None):
        QDockWidget.__init__(self, parent.tr("Log") if parent is not None else "Log", parent)
        self.setObjectName("logDock")
        self.setToolTip(self.tr(
            "The run log for this session, the same lines written to the "
            ".kroppy.log file beside the PDF. New lines appear as they are "
            "written. The view follows the newest line while you are at the "
            "bottom; scroll up to pause, and back to the bottom to follow again."))
        try:
            areas = (Qt.DockWidgetArea.BottomDockWidgetArea
                     | Qt.DockWidgetArea.TopDockWidgetArea
                     | Qt.DockWidgetArea.LeftDockWidgetArea
                     | Qt.DockWidgetArea.RightDockWidgetArea)
        except AttributeError:
            areas = (Qt.BottomDockWidgetArea | Qt.TopDockWidgetArea
                     | Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.setAllowedAreas(areas)

        try:
            expanding = QSizePolicy.Policy.Expanding
            preferred = QSizePolicy.Policy.Preferred
        except AttributeError:
            expanding = QSizePolicy.Expanding
            preferred = QSizePolicy.Preferred

        body = QWidget(self)
        body.setObjectName("logDockBody")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(6, 6, 6, 6)

        tools = QWidget(body)
        tools.setObjectName("logDockTools")
        row = QHBoxLayout(tools)
        row.setContentsMargins(0, 0, 0, 0)

        filter_tip = self.tr(
            "Show only lines that contain this text. Leave empty to show every "
            "line. The filter is case-insensitive and does not change the log file.")
        self.labelFilter = QLabel(self.tr("Filter"), tools)
        self.labelFilter.setObjectName("logFilterLabel")
        self.labelFilter.setToolTip(filter_tip)
        self.editFilter = QLineEdit(tools)
        self.editFilter.setObjectName("logFilter")
        self.editFilter.setToolTip(filter_tip)
        self.editFilter.setPlaceholderText(self.tr("Filter lines…"))
        self.editFilter.setClearButtonEnabled(True)
        self.editFilter.setSizePolicy(expanding, preferred)
        self.btnCopy = QPushButton(self.tr("Copy"), tools)
        self.btnCopy.setObjectName("logCopy")
        self.btnCopy.setToolTip(self.tr(
            "Copy the lines currently shown to the clipboard. You can also "
            "select text in the log and copy with the usual shortcut."))
        self.btnClear = QPushButton(self.tr("Clear view"), tools)
        self.btnClear.setObjectName("logClear")
        self.btnClear.setToolTip(self.tr(
            "Clear this view only. The log file on disk is not deleted, and "
            "new lines will still appear here as they are written."))
        row.addWidget(self.labelFilter)
        row.addWidget(self.editFilter, 1)
        row.addWidget(self.btnCopy)
        row.addWidget(self.btnClear)
        layout.addWidget(tools)

        self.editLog = QPlainTextEdit(body)
        self.editLog.setObjectName("logView")
        self.editLog.setReadOnly(True)
        self.editLog.setUndoRedoEnabled(False)
        self.editLog.setFont(_mono_font())
        self.editLog.setSizePolicy(expanding, expanding)
        try:
            wrap = QPlainTextEdit.LineWrapMode.NoWrap
        except AttributeError:
            wrap = QPlainTextEdit.NoWrap
        self.editLog.setLineWrapMode(wrap)
        self.editLog.setMaximumBlockCount(MAX_LOG_LINES)
        self.editLog.setPlaceholderText(self.tr(
            "Run log lines appear here as they are written."))
        self.editLog.setToolTip(self.tr(
            "The run log, newest at the bottom, in a monospace font. The view "
            "keeps the last %1 lines. It follows new lines while you are at the "
            "bottom; scroll up to pause. Select text to copy it.").replace(
                "%1", str(MAX_LOG_LINES)))
        layout.addWidget(self.editLog, 1)
        self.setWidget(body)

        self._lines = deque(maxlen=MAX_LOG_LINES)
        self._pending = deque()
        self._pending_lock = __import__("threading").Lock()
        self._follow = True
        self._filter = ""
        self._scrolling = False
        # Ignore valueChanged until after the dock has a real layout; otherwise
        # a 0-range scrollbar, then a later jump of the range, looks like the
        # user scrolled up and follow is turned off.
        self._opening = False

        self._timer = QTimer(self)
        self._timer.setInterval(_FLUSH_MS)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._flush)
        try:
            queued = Qt.ConnectionType.QueuedConnection
        except AttributeError:
            queued = Qt.QueuedConnection
        self._flush_requested.connect(self._arm_timer, queued)

        self.editFilter.textChanged.connect(self._on_filter_changed)
        self.btnClear.clicked.connect(self.clear_view)
        self.btnCopy.clicked.connect(self.copy_view)
        self.editLog.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.editLog.verticalScrollBar().rangeChanged.connect(self._on_range_changed)
        self.destroyed.connect(self._detach)

        self.visibilityChanged.connect(self._on_visibility)
        self._attach()
        self._seed()
        # The scrollbar often has no range until the dock is actually shown.
        QTimer.singleShot(0, self.scroll_to_newest)

    def _attach(self):
        from krop.activitylog import add_log_listener
        add_log_listener(self._on_log_line)

    def _detach(self, *_args):
        try:
            from krop.activitylog import remove_log_listener
            remove_log_listener(self._on_log_line)
        except Exception:
            pass

    def _seed(self):
        from krop.activitylog import tail
        try:
            existing = tail(MAX_LOG_LINES)
        except Exception:
            existing = []
        if existing:
            self._lines.extend(existing)
            self._rebuild()

    def _on_log_line(self, line):
        text = line[:-1] if line.endswith("\n") else line
        if not text:
            return
        with self._pending_lock:
            self._pending.append(text)
        self._flush_requested.emit()

    def _arm_timer(self):
        if not self._timer.isActive():
            self._timer.start()

    def _on_scroll(self, *_args):
        if self._scrolling or self._opening:
            return
        bar = self.editLog.verticalScrollBar()
        # A hidden or un-laid-out view reports maximum 0; that is not a pause.
        if bar.maximum() <= 0 or not self.isVisible():
            return
        self._follow = self.at_bottom()

    def _on_range_changed(self, *_args):
        # The range often becomes real only after the dock is shown and laid
        # out. If we are following, jump to the new maximum.
        if self._follow or self._opening:
            self._scroll_to_end()

    def at_bottom(self):
        bar = self.editLog.verticalScrollBar()
        return int(bar.value()) >= int(bar.maximum()) - 2

    def is_following(self):
        return bool(self._follow)

    def showEvent(self, event):
        QDockWidget.showEvent(self, event)
        self.scroll_to_newest()

    def resizeEvent(self, event):
        QDockWidget.resizeEvent(self, event)
        if (self._follow or self._opening) and self.isVisible():
            self._scroll_to_end()

    def _on_visibility(self, visible):
        if visible:
            self.scroll_to_newest()

    def scroll_to_newest(self):
        """Jump to the newest line and resume follow mode."""
        self._follow = True
        self._opening = True
        self._scroll_to_end()
        # Layout may still be settling (first show, or a dock just un-hidden).
        # One deferred pass is not always enough on macOS, so do two.
        QTimer.singleShot(0, self._finish_open_scroll)

    def _finish_open_scroll(self):
        self._follow = True
        self._scroll_to_end()
        QTimer.singleShot(0, self._release_open_scroll)

    def _release_open_scroll(self):
        self._follow = True
        self._scroll_to_end()
        self._opening = False

    def _on_filter_changed(self, text):
        self._filter = (text or "").casefold()
        self._follow = True
        self._rebuild()
        self.scroll_to_newest()

    def _visible(self, line):
        if not self._filter:
            return True
        return self._filter in line.casefold()

    def _rebuild(self):
        shown = [line for line in self._lines if self._visible(line)]
        bar = self.editLog.verticalScrollBar()
        bar.blockSignals(True)
        try:
            self.editLog.setPlainText("\n".join(shown))
            if self._follow:
                bar.setValue(bar.maximum())
        finally:
            bar.blockSignals(False)
        if self._follow:
            self._scroll_to_end()

    def _scroll_to_end(self):
        bar = self.editLog.verticalScrollBar()
        self._scrolling = True
        bar.blockSignals(True)
        try:
            # Move the cursor too, so QPlainTextEdit's own follow-the-end
            # path agrees with the scrollbar.
            cursor = self.editLog.textCursor()
            try:
                end = QTextCursor.MoveOperation.End
            except AttributeError:
                end = QTextCursor.End
            cursor.movePosition(end)
            self.editLog.setTextCursor(cursor)
            bar.setValue(bar.maximum())
        finally:
            bar.blockSignals(False)
            self._scrolling = False
        self._follow = True

    def _flush(self):
        with self._pending_lock:
            batch = list(self._pending)
            self._pending.clear()
        if not batch:
            return
        follow = self._follow
        bar = self.editLog.verticalScrollBar()
        old = bar.value()
        added = []
        for line in batch:
            self._lines.append(line)
            if self._visible(line):
                added.append(line)
        if added:
            text = "\n".join(added)
            current = self.editLog.toPlainText()
            bar.blockSignals(True)
            try:
                if current:
                    self.editLog.appendPlainText(text)
                else:
                    self.editLog.setPlainText(text)
            finally:
                bar.blockSignals(False)
        if follow:
            self._scroll_to_end()
        else:
            bar.setValue(min(old, bar.maximum()))

    def clear_view(self):
        """Forget lines in this view. The log file is not changed."""
        with self._pending_lock:
            self._pending.clear()
        self._lines.clear()
        bar = self.editLog.verticalScrollBar()
        bar.blockSignals(True)
        try:
            self.editLog.clear()
        finally:
            bar.blockSignals(False)
        self._follow = True

    def copy_view(self):
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        cursor = self.editLog.textCursor()
        selected = cursor.selectedText()
        if selected:
            # selectedText uses U+2029 for paragraph separators
            clipboard.setText(selected.replace("\u2029", "\n"))
        else:
            clipboard.setText(self.editLog.toPlainText())

    def line_count(self):
        return len(self._lines)

    def visible_text(self):
        return self.editLog.toPlainText()
