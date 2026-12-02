# -*- coding: utf-8 -*-
"""The Advanced-tab recover-crops checkbox shares Open/RecoverCrops with the Open dialog."""


def test_advanced_recover_crops_checkbox_matches_and_updates_setting(window, qapp, tmp_path):
    from krop.qt import QSettings

    settings = QSettings()
    settings.setValue("Open/RecoverCrops", "true")
    w = window
    w._sync_recover_crops_box()
    qapp.processEvents()
    box = w.checkRecoverCrops
    assert box is not None
    assert box.isChecked() is True
    # It lives on the Advanced tab.
    assert w.ui.tabAdvanced.findChild(type(box), "recoverCrops") is box

    box.setChecked(False)
    qapp.processEvents()
    assert QSettings().value("Open/RecoverCrops", "true") == "false"
    assert w.recoverCrops is False

    # A change made the way the Open dialog writes the setting is reflected here.
    QSettings().setValue("Open/RecoverCrops", "true")
    w._sync_recover_crops_box()
    qapp.processEvents()
    assert box.isChecked() is True
    assert w.recoverCrops is True
