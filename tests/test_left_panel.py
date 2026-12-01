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
        pref = preferred_left_panel_width(tab)
        # Default is the labels' unwrapped text plus chrome, not half the window.
        assert tab.width() < w.width() * 0.45
        assert tab.width() >= pref
        assert tab.width() <= pref + 24
        # The long Recrop label no longer sets a 450px-wide floor.
        assert tab.minimumSizeHint().width() < 300
        # The splitter can still be dragged narrower than the default.
        splitter.setSizes([200, max(400, sum(splitter.sizes()) - 200)])
        qapp.processEvents()
        assert tab.width() <= 230
        # A saved width below the content floor is raised on the next start.
        settings.setValue("Window/Splitter", splitter.saveState())
        w2 = MainWindow()
        w2.resize(949, 736)
        w2.show()
        qapp.processEvents()
        assert w2.ui.tabWidget.width() >= preferred_left_panel_width(w2.ui.tabWidget)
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
        assert w3.ui.tabWidget.width() >= wide - 8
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

