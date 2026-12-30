"""The Analysis dock starts closed and stays closed on every new file load."""
import os
import shutil
import time

from conftest import DATA


def _pump(qapp, seconds=0.5):
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)


def _other(tmp_path, name):
    p = tmp_path / name
    shutil.copy(os.path.join(DATA, "scanlike.pdf"), p)
    return str(p)


def test_analysis_closed_on_launch_even_if_saved_open(qapp, tmp_path, monkeypatch):
    from krop.qt import QSettings
    from krop.mainwindow import MainWindow
    QSettings().setValue("Window/Analysis", "true")
    w = MainWindow()
    try:
        w.show()
        _pump(qapp)
        assert not w.analysisPanel.isVisible()
        assert not w.actionAnalysis.isChecked()
    finally:
        w.close()
        QSettings().setValue("Window/Analysis", "false")


def test_new_file_closes_analysis_and_opening_dock_starts_it(window, scan, tmp_path, qapp):
    w = window
    w.show()
    _pump(qapp, 0.1)
    assert not w.analysisPanel.isVisible()

    w.openFile(scan, False)
    _pump(qapp)
    assert not w.analysisPanel.isVisible()
    assert w._analysis_job is None

    # Opening the dock starts analysis for the current file.
    w.actionAnalysis.setChecked(True)
    _pump(qapp, 0.1)
    assert w.analysisPanel.isVisible()
    assert w._analysis_started_for == w._analysis_source
    assert w._analysis_source

    # Loading another file closes the dock again and runs no analysis.
    w.openFile(_other(tmp_path, "second.pdf"), False)
    _pump(qapp)
    assert not w.analysisPanel.isVisible()
    assert not w.actionAnalysis.isChecked()
    assert w._analysis_job is None
    assert w._analysis_started_for is None

    w.actionAnalysis.setChecked(True)
    _pump(qapp, 0.1)
    assert w._analysis_started_for == w._analysis_source
    assert "second" in os.path.basename(w._analysis_source)
