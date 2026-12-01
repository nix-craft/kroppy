"""The left settings tabs should start at content width and be allowed to shrink."""
from PyQt6.QtCore import QSettings


def test_left_panel_defaults_to_content_width_and_can_shrink(qapp):
    settings = QSettings()
    previous = settings.value("Window/Splitter", "")
    settings.remove("Window/Splitter")
    try:
        from krop.mainwindow import MainWindow
        from krop.wrapctrl import preferred_left_panel_width
        w = MainWindow()
        w.resize(949, 736)
        w.show()
        qapp.processEvents()
        tab = w.ui.tabWidget
        splitter = w.ui.splitter
        pane = splitter.widget(0)
        assert tab.currentIndex() == 0
        assert tab.tabText(0) == "Basic"
        pref = preferred_left_panel_width(tab)
        # Default is the labels' unwrapped text plus chrome, not half the window.
        assert pane.width() < w.width() * 0.6
        assert pane.width() >= pref - 2
        assert pane.width() <= pref + 24
        # The long Recrop label no longer sets a 450px-wide floor.
        assert tab.minimumSizeHint().width() < 300
        # The splitter can still be dragged narrower than the default.
        splitter.setSizes([200, max(400, sum(splitter.sizes()) - 200)])
        qapp.processEvents()
        assert pane.width() <= 230
        # A saved width below the content floor is raised on the next start.
        settings.setValue("Window/Splitter", splitter.saveState())
        w2 = MainWindow()
        w2.resize(949, 736)
        w2.show()
        qapp.processEvents()
        assert w2.ui.splitter.widget(0).width() >= preferred_left_panel_width(w2.ui.tabWidget) - 2
        w2.close()
        # A saved width above the floor is kept.
        wide = preferred_left_panel_width(tab) + 40
        splitter.setSizes([wide, max(200, sum(splitter.sizes()) - wide)])
        qapp.processEvents()
        settings.setValue("Window/Splitter", splitter.saveState())
        w3 = MainWindow()
        w3.resize(949, 736)
        w3.show()
        qapp.processEvents()
        assert w3.ui.splitter.widget(0).width() >= wide - 8
        w3.close()
        w.close()
        qapp.processEvents()
    finally:
        if previous:
            settings.setValue("Window/Splitter", previous)
        else:
            settings.remove("Window/Splitter")


def test_merge_identical_sits_under_hard_crop(qapp):
    from PyQt6.QtCore import QSettings
    from PyQt6.QtWidgets import QCheckBox
    settings = QSettings()
    previous = settings.value("Save/DedupImages", "")
    settings.setValue("Save/DedupImages", "false")
    try:
        from krop.mainwindow import MainWindow
        w = MainWindow()
        layout = w.ui.verticalLayout_4
        hard = layout.indexOf(w.ui.checkHardCrop)
        merge = layout.indexOf(w.checkDedup)
        assert hard >= 0
        assert merge == hard + 1
        assert w.checkDedup.parent() is w.ui.tabBasic or w.checkDedup.parent() is layout.parent()
        assert w.ui.toolBar.findChild(QCheckBox, "dedupImages") is None
        w.resize(949, 736)
        w.show()
        qapp.processEvents()
        merge_rect = w.checkDedup.geometry()
        group_rect = w.ui.groupPDFOperations.geometry()
        assert merge_rect.bottom() < group_rect.top()
        assert not merge_rect.intersects(group_rect)
        w.checkDedup.setChecked(True)
        assert settings.value("Save/DedupImages") == "true"
        w.checkDedup.setChecked(False)
        assert settings.value("Save/DedupImages") == "false"
        w.close()
        qapp.processEvents()
    finally:
        if previous:
            settings.setValue("Save/DedupImages", previous)
        else:
            settings.remove("Save/DedupImages")



def test_window_fits_available_screen(qapp, monkeypatch):
    from PyQt6.QtCore import QRect, QSettings
    from krop.mainwindow import MainWindow
    from krop import wrapctrl
    settings = QSettings()
    previous = settings.value("Window/Geometry", "")
    settings.remove("Window/Geometry")
    try:
        monkeypatch.setattr(
            wrapctrl, "available_screen_geometry",
            lambda widget: QRect(0, 23, 1280, 777))
        w = MainWindow()
        w.resize(949, 1040)
        w.move(-40, -10)
        wrapctrl.fit_window_to_screen(w)
        assert w.height() <= 777
        assert w.width() <= 1280
        geo = w.frameGeometry()
        assert geo.x() >= 0
        assert geo.y() >= 23
        assert geo.x() + geo.width() <= 1280
        assert geo.y() + geo.height() <= 23 + 777
        # A later resize, like a deferred restoreGeometry, must also be clamped.
        w.resize(949, 1040)
        w.show()
        for _ in range(8):
            qapp.processEvents()
        geo = w.frameGeometry()
        assert geo.height() <= 777
        assert geo.width() <= 1280
        assert geo.x() >= 0
        assert geo.y() >= 23
        assert geo.x() + geo.width() <= 1280
        assert geo.y() + geo.height() <= 23 + 777
        w.close()
        qapp.processEvents()
    finally:
        if previous:
            settings.setValue("Window/Geometry", previous)
        else:
            settings.remove("Window/Geometry")


def test_basic_labels_wrap_instead_of_clipping_when_narrowed(qapp):
    settings = QSettings()
    previous = settings.value("Window/Splitter", "")
    settings.remove("Window/Splitter")
    try:
        from krop.mainwindow import MainWindow
        from krop.wrapctrl import (
            left_panel_layout_report, preferred_left_panel_width, _settings_page,
        )
        w = MainWindow()
        w.resize(949, 736)
        w.show()
        qapp.processEvents()
        tab = w.ui.tabWidget
        splitter = w.ui.splitter
        pref = preferred_left_panel_width(tab)
        report = left_panel_layout_report(w)
        include = [c for c in report["controls"] if c["text"] == "Include pages without selections"][0]
        assert include["visible"]
        assert not include["wrapped"]
        assert not include["clipped"]
        advanced = None
        for index in range(tab.count()):
            if tab.tabText(index).strip().lower() == "advanced":
                advanced = _settings_page(tab, index)
        assert advanced is not None
        advanced_pref = preferred_left_panel_width(tab, page=advanced)
        assert pref < advanced_pref
        assert splitter.widget(0).width() <= pref + 24
        splitter.setSizes([160, max(400, sum(splitter.sizes()) - 160)])
        for _ in range(6):
            qapp.processEvents()
        report = left_panel_layout_report(w)
        include = [c for c in report["controls"] if c["text"] == "Include pages without selections"][0]
        assert include["visible"]
        assert include["wrapped"]
        assert not include["clipped"]
        box = w.ui.checkIncludePagesWithoutSelections
        assert box.height() > box.fontMetrics().height() + 8
        tab.setCurrentIndex(1)
        for _ in range(6):
            qapp.processEvents()
        report = left_panel_layout_report(w)
        recrop = [c for c in report["controls"] if "Re-detect margins" in (c["text"] or "")][0]
        assert recrop["visible"]
        assert recrop["wrapped"]
        assert not recrop["clipped"]
        w.close()
        qapp.processEvents()
    finally:
        if previous:
            settings.setValue("Window/Splitter", previous)
        else:
            settings.remove("Window/Splitter")
