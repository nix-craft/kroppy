"""Left-panel spins ignore the mouse wheel until they have keyboard focus."""
from krop.qt import *
from krop.wrapctrl import _strong_focus, protect_wheel_widgets, wheel_control


def _enum(qt6, qt5):
    cur = Qt
    for name in qt6.split("."):
        cur = getattr(cur, name, None)
        if cur is None:
            break
    else:
        return cur
    return getattr(Qt, qt5)


def _wheel_event(widget, angle=120):
    """One notch of vertical wheel, compatible with PyQt5 and PyQt6."""
    local = widget.rect().center()
    global_pos = widget.mapToGlobal(local)
    pixel = QPoint(0, 0)
    delta = QPoint(0, int(angle))
    no_button = _enum("MouseButton.NoButton", "NoButton")
    no_mod = _enum("KeyboardModifier.NoModifier", "NoModifier")
    no_phase = _enum("ScrollPhase.NoScrollPhase", "NoScrollPhase")
    try:
        return QWheelEvent(
            QPointF(local), QPointF(global_pos), pixel, delta,
            no_button, no_mod, no_phase, False,
        )
    except TypeError:
        orientation = _enum("Orientation.Vertical", "Vertical")
        return QWheelEvent(
            local, global_pos, pixel, delta, 0, orientation, no_button, no_mod,
        )


def _send_wheel(widget, angle=120):
    event = _wheel_event(widget, angle)
    QApplication.sendEvent(widget, event)
    # The line-edit child is often the widget under the cursor.
    line = getattr(widget, "lineEdit", lambda: None)()
    if line is not None:
        QApplication.sendEvent(line, _wheel_event(line, angle))


def test_unfocused_spinbox_ignores_wheel_until_focused(qapp):
    host = QWidget()
    layout = QVBoxLayout(host)
    spin = QSpinBox()
    spin.setRange(0, 100)
    spin.setValue(10)
    spin.setSingleStep(1)
    layout.addWidget(spin)
    protect_wheel_widgets(host)
    assert spin.focusPolicy() == _strong_focus()
    host.resize(200, 80)
    host.show()
    qapp.processEvents()
    host.activateWindow()
    host.setFocus()
    spin.clearFocus()
    qapp.processEvents()
    assert not spin.hasFocus()
    before = spin.value()
    _send_wheel(spin, 120)
    qapp.processEvents()
    assert spin.value() == before

    reason = _enum("FocusReason.OtherFocusReason", "OtherFocusReason")
    spin.setFocus(reason)
    qapp.processEvents()
    assert spin.hasFocus()
    _send_wheel(spin, 120)
    qapp.processEvents()
    assert spin.value() == before + spin.singleStep()
    host.close()


def test_left_panel_spins_and_combos_use_strong_focus(qapp):
    from krop.mainwindow import MainWindow

    window = MainWindow()
    pane = window.findChild(QWidget, "leftPane")
    assert pane is not None
    assert getattr(pane, "_unfocused_wheel_filter", None) is not None
    policy = _strong_focus()
    widgets = (
        list(pane.findChildren(QSpinBox))
        + list(pane.findChildren(QDoubleSpinBox))
        + list(pane.findChildren(QComboBox))
    )
    assert widgets, "expected spin or combo boxes on the left panel"
    for widget in widgets:
        assert widget.focusPolicy() == policy, widget.objectName()
        assert wheel_control(widget) is widget
    # Cleanup is created before the pane wraps the tabs; it must still be guarded.
    assert window.spinCleanupEdgePasses.focusPolicy() == policy
    window.close()
    qapp.processEvents()
