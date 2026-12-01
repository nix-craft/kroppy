
"""Verbose analysis logging can be turned on from the CLI, env, or Settings."""
from krop.activitylog import is_verbose, normalize_level, set_level
from krop.analyzepanel import _log_job


def test_normalize_and_set_level():
    assert normalize_level("VERBOSE") == "verbose"
    assert normalize_level("debug") == "verbose"
    assert normalize_level("info") == "info"
    prev = "verbose" if is_verbose() else "info"
    try:
        set_level("verbose")
        assert is_verbose()
        set_level("info")
        assert not is_verbose()
    finally:
        set_level(prev)


def test_verbose_level_logs_jobs(tmp_path):
    from krop import activitylog
    path = tmp_path / "kroppy.log"
    prev_mode = activitylog._mode
    prev_f = activitylog._f
    prev_path = activitylog._path
    prev_level = "verbose" if is_verbose() else "info"
    fh = open(path, "w", encoding="utf-8")
    try:
        activitylog._mode = "explicit"
        activitylog._f = fh
        activitylog._path = str(path)
        set_level("info")
        _log_job("queued", {"kind": "page", "page": 0, "cheap": True})
        fh.flush()
        assert "queued" not in path.read_text()
        set_level("verbose")
        _log_job("started", {
            "kind": "measure", "page": 1, "xref": 20, "target": "jpeg-45",
        })
        fh.flush()
        text = path.read_text()
        assert "started measure p2 xref 20 jpeg-45" in text
    finally:
        try:
            fh.close()
        except Exception:
            pass
        activitylog._mode = prev_mode
        activitylog._f = prev_f
        activitylog._path = prev_path
        set_level(prev_level)


def test_verbose_menu_toggles_level(qapp):
    from PyQt6.QtCore import QSettings
    from krop.mainwindow import MainWindow
    settings = QSettings()
    previous = settings.value("Log/Level", "")
    settings.setValue("Log/Level", "info")
    prev = "verbose" if is_verbose() else "info"
    try:
        set_level("info")
        w = MainWindow()
        w.syncVerboseLogAction()
        assert w.actionVerboseLog.isCheckable()
        assert not w.actionVerboseLog.isChecked()
        w.actionVerboseLog.setChecked(True)
        assert is_verbose()
        assert settings.value("Log/Level") == "verbose"
        w.actionVerboseLog.setChecked(False)
        assert not is_verbose()
        w.close()
        qapp.processEvents()
    finally:
        set_level(prev)
        if previous:
            settings.setValue("Log/Level", previous)
        else:
            settings.remove("Log/Level")
