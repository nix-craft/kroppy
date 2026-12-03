# -*- coding: utf-8 -*-
"""Live Log panel: listener, follow-scroll, filter, clear, and settings."""
import os

import pytest

from krop.activitylog import add_log_listener, remove_log_listener, log, log_path
from krop.logpanel import MAX_LOG_LINES, LogPanel


def _style(qapp):
    from krop.qt import QStyleFactory
    keys = {k.lower(): k for k in QStyleFactory.keys()}
    for name in ("macos", "macintosh", "fusion"):
        if name in keys:
            qapp.setStyle(QStyleFactory.create(keys[name]))
            return keys[name]
    pytest.fail("no macos or Fusion style: %s" % list(keys))


def _flush(panel, qapp):
    panel._flush()
    qapp.processEvents()


def test_log_notifies_in_process_listener():
    seen = []

    def collect(line):
        seen.append(line)

    import krop.activitylog as al
    old_mode, old_f = al._mode, al._f
    add_log_listener(collect)
    try:
        al._mode = "explicit"
        al._f = None
        log("TEST", "hello-listener")
    finally:
        remove_log_listener(collect)
        al._mode = old_mode
        al._f = old_f
    assert any("hello-listener" in line and "TEST" in line for line in seen)


def test_log_panel_shows_filter_clear_and_keeps_file(qapp, tmp_path):
    from krop.mainwindow import MainWindow
    import krop.activitylog as al

    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    _style(qapp)
    w = MainWindow()
    w.resize(640, 480)
    w.show()
    qapp.processEvents()
    panel = w.logPanel
    assert panel is not None
    assert w.actionLog is not None
    assert "Shift+L" in (w.actionLog.shortcut().toString() or "")
    assert not panel.isVisible()
    w.actionLog.setChecked(True)
    qapp.processEvents()
    assert panel.isVisible()

    missing = []
    for widget in (panel, panel.editLog, panel.editFilter, panel.labelFilter,
                   panel.btnClear, panel.btnCopy, w.actionLog):
        if not (widget.toolTip() or "").strip():
            missing.append(getattr(widget, "objectName", lambda: type(widget).__name__)())
    assert missing == []

    log_file = tmp_path / "sample.kroppy.log"
    log_file.write_text("kept on disk\n", encoding="utf-8")
    old_mode, old_f, old_path = al._mode, al._f, al._path
    fh = open(log_file, "a", encoding="utf-8")
    try:
        al._mode = "explicit"
        al._f = fh
        al._path = str(log_file)
        log("TEST", "alpha-line")
        log("TEST", "beta-line")
        log("TEST", "gamma-other")
        _flush(panel, qapp)
        text = panel.visible_text()
        assert "alpha-line" in text and "beta-line" in text and "gamma-other" in text

        panel.editFilter.setText("beta")
        qapp.processEvents()
        shown = panel.visible_text()
        assert "beta-line" in shown
        assert "alpha-line" not in shown
        assert "gamma-other" not in shown

        before = log_file.read_text(encoding="utf-8")
        panel.btnClear.click()
        qapp.processEvents()
        assert panel.visible_text() == ""
        assert panel.line_count() == 0
        assert log_file.read_text(encoding="utf-8") == before
        assert "kept on disk" in before
        assert log_path() == str(log_file)

        log("TEST", "after-clear")
        _flush(panel, qapp)
        # Filter still set to beta, so the new line is kept but not shown.
        assert "after-clear" not in panel.visible_text()
        panel.editFilter.setText("")
        qapp.processEvents()
        assert "after-clear" in panel.visible_text()
    finally:
        al._mode = old_mode
        al._f = old_f
        al._path = old_path
        try:
            fh.close()
        except Exception:
            pass
    w.close()
    qapp.processEvents()


def test_log_panel_follow_scrolls_until_user_scrolls_up(qapp):
    from krop.mainwindow import MainWindow

    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    _style(qapp)
    w = MainWindow()
    w.resize(640, 480)
    w.actionLog.setChecked(True)
    w.show()
    qapp.processEvents()
    panel = w.logPanel
    panel.editLog.resize(400, 80)
    qapp.processEvents()
    for i in range(80):
        panel._on_log_line("row %03d filler filler filler\n" % i)
    _flush(panel, qapp)
    qapp.processEvents()
    assert panel.at_bottom()
    assert panel.is_following()

    bar = panel.editLog.verticalScrollBar()
    if bar.maximum() <= 0:
        w.close()
        qapp.processEvents()
        pytest.skip("offscreen log view did not become scrollable")
    bar.setValue(0)
    qapp.processEvents()
    assert not panel.at_bottom()
    assert not panel.is_following()
    before = bar.value()
    panel._on_log_line("new-while-paused\n")
    _flush(panel, qapp)
    qapp.processEvents()
    assert "new-while-paused" in panel.visible_text()
    assert bar.value() <= before + 2
    assert not panel.is_following()

    bar.setValue(bar.maximum())
    qapp.processEvents()
    assert panel.is_following()
    panel._on_log_line("new-while-following\n")
    _flush(panel, qapp)
    qapp.processEvents()
    assert panel.at_bottom()
    assert "new-while-following" in panel.visible_text()
    w.close()
    qapp.processEvents()


def test_log_panel_bounds_line_count(qapp):
    panel = LogPanel()
    cap = MAX_LOG_LINES
    for i in range(cap + 25):
        panel._on_log_line("n=%d\n" % i)
    panel._flush()
    qapp.processEvents()
    assert panel.line_count() == cap
    text = panel.visible_text()
    assert "n=0" not in text
    assert "n=%d" % (cap + 24) in text
    panel._detach()
    panel.close()


def test_log_panel_settings_and_layout(qapp):
    from krop.mainwindow import MainWindow
    from krop.qt import QSettings

    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    _style(qapp)
    w = MainWindow()
    w.resize(640, 480)
    w.show()
    qapp.processEvents()
    w.actionLog.setChecked(True)
    qapp.processEvents()
    assert w.logPanel.isVisible()
    w.writeSettings()
    assert str(QSettings().value("Window/Log", "")).lower() == "true"
    w.actionLog.setChecked(False)
    w.writeSettings()
    assert str(QSettings().value("Window/Log", "")).lower() == "false"

    # No hard-coded widths: the filter and log view can shrink and grow.
    panel = w.logPanel
    for widget in (panel.editFilter, panel.editLog):
        assert widget.minimumWidth() <= 40, widget.objectName()
        assert widget.maximumWidth() >= 4000, widget.objectName()
    w.close()
    qapp.processEvents()

def _settle(qapp):
    # The panel defers scroll-to-end across two zero-delay timers after show.
    qapp.processEvents()
    qapp.processEvents()
    qapp.processEvents()


def test_log_panel_starts_and_reshows_scrolled_to_end(qapp):
    from krop.mainwindow import MainWindow

    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    _style(qapp)
    w = MainWindow()
    w.resize(640, 480)
    w.actionLog.setChecked(True)
    w.show()
    _settle(qapp)
    panel = w.logPanel
    panel.editLog.resize(400, 80)
    _settle(qapp)
    for i in range(80):
        panel._on_log_line("start %03d filler filler filler\n" % i)
    _flush(panel, qapp)
    _settle(qapp)
    bar = panel.editLog.verticalScrollBar()
    if bar.maximum() <= 0:
        w.close()
        qapp.processEvents()
        pytest.skip("offscreen log view did not become scrollable")
    assert bar.value() == bar.maximum()
    assert panel.at_bottom()
    assert panel.is_following()

    # Hide, append lines while hidden, then show: jump to the newest and follow.
    w.actionLog.setChecked(False)
    _settle(qapp)
    assert not panel.isVisible()
    for i in range(40):
        panel._on_log_line("later %03d filler filler filler\n" % i)
    _flush(panel, qapp)
    w.actionLog.setChecked(True)
    _settle(qapp)
    assert panel.isVisible()
    bar = panel.editLog.verticalScrollBar()
    assert bar.value() == bar.maximum()
    assert panel.at_bottom()
    assert panel.is_following()
    assert "later 039" in panel.visible_text()

    # Further appends while following stay pinned to the newest line.
    for i in range(20):
        panel._on_log_line("more %03d filler filler filler\n" % i)
    _flush(panel, qapp)
    _settle(qapp)
    bar = panel.editLog.verticalScrollBar()
    assert bar.value() == bar.maximum()
    assert panel.is_following()
    assert "more 019" in panel.visible_text()

    # Scrolling up pauses follow; a filter change jumps back to the end.
    bar = panel.editLog.verticalScrollBar()
    bar.setValue(0)
    _settle(qapp)
    assert not panel.at_bottom()
    assert not panel.is_following()
    panel.editFilter.setText("later")
    _settle(qapp)
    assert panel.at_bottom()
    assert panel.is_following()
    assert "later 039" in panel.visible_text()
    assert "start 000" not in panel.visible_text()

    # Scrolling up again, then Clear view, resumes follow.
    bar = panel.editLog.verticalScrollBar()
    if bar.maximum() > 0:
        bar.setValue(0)
        _settle(qapp)
    panel.btnClear.click()
    _settle(qapp)
    assert panel.visible_text() == ""
    assert panel.is_following()
    w.close()
    qapp.processEvents()
