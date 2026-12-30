"""Opening the Analysis panel lists every page with its status, without analyzing."""
import time

from test_color_scan_ondemand import _pdf


def _pump(qapp, seconds=0.5):
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)


def _statuses(panel):
    tree = panel.tree
    col = 6
    return [tree.topLevelItem(i).text(col) for i in range(tree.topLevelItemCount())]


def test_opening_panel_lists_every_page_without_analyzing(qapp, tmp_path):
    from krop.mainwindow import MainWindow
    src = _pdf(tmp_path / "p.pdf", 30, lambda i: i == 2)
    w = MainWindow()
    try:
        w.show()
        w.openFile(src, False)
        _pump(qapp)
        w.ui.radioSelIndividual.setChecked(True)
        w.slotTrimMarginsEveryPage()
        tabs = w.ui.tabWidget
        adv = w.ui.tabAdvanced
        while adv is not None and tabs.indexOf(adv) < 0:
            adv = adv.parentWidget()
        tabs.setCurrentWidget(adv)
        _pump(qapp)
        panel = w.analysisPanel
        panel.show()
        _pump(qapp)
        assert panel.tree.topLevelItemCount() == 30
        assert set(_statuses(panel)) == {"not analyzed"}
        assert [panel.tree.topLevelItem(i).text(0) for i in range(30)] == [str(i) for i in range(1, 31)]
        assert not panel._manual_started
        assert not panel._manual_running
        assert getattr(w, "_analysis_job", None) is None

        # Analyze all fills the same rows with results.
        panel.analyzeAllButton.click()
        end = time.time() + 60
        while not panel._manual_done and time.time() < end:
            qapp.processEvents()
            time.sleep(0.01)
        assert panel._manual_done
        assert panel.tree.topLevelItemCount() == 30
        assert "not analyzed" not in _statuses(panel)

        # Reopening the panel keeps the results.
        panel.hide()
        _pump(qapp, 0.2)
        panel.show()
        _pump(qapp)
        assert panel.tree.topLevelItemCount() == 30
        assert "not analyzed" not in _statuses(panel)
    finally:
        w.close()
        qapp.processEvents()
