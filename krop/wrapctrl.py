# -*- coding: utf-8 -*-
"""Checkboxes and radios whose labels wrap so a side panel can shrink."""
from krop.qt import *

try:
    _WORD_WRAP = Qt.TextFlag.TextWordWrap
    _ALIGN_LEFT = Qt.AlignmentFlag.AlignLeft
    _ALIGN_VCENTER = Qt.AlignmentFlag.AlignVCenter
except AttributeError:
    _WORD_WRAP = Qt.TextWordWrap
    _ALIGN_LEFT = Qt.AlignLeft
    _ALIGN_VCENTER = Qt.AlignVCenter

try:
    _PM_INDICATOR_WIDTH = QStyle.PixelMetric.PM_IndicatorWidth
    _PM_INDICATOR_HEIGHT = QStyle.PixelMetric.PM_IndicatorHeight
    _PE_CHECK = QStyle.PrimitiveElement.PE_IndicatorCheckBox
    _PE_RADIO = QStyle.PrimitiveElement.PE_IndicatorRadioButton
except AttributeError:
    _PM_INDICATOR_WIDTH = QStyle.PM_IndicatorWidth
    _PM_INDICATOR_HEIGHT = QStyle.PM_IndicatorHeight
    _PE_CHECK = QStyle.PE_IndicatorCheckBox
    _PE_RADIO = QStyle.PE_IndicatorRadioButton

try:
    _PM_LABEL_SPACING = QStyle.PixelMetric.PM_CheckBoxLabelSpacing
except AttributeError:
    try:
        _PM_LABEL_SPACING = QStyle.PM_CheckBoxLabelSpacing
    except AttributeError:
        _PM_LABEL_SPACING = None

try:
    _WINDOW_TEXT = QPalette.ColorRole.WindowText
except AttributeError:
    _WINDOW_TEXT = QPalette.WindowText

# Narrowest useful width: indicator plus a short wrapped label.
_MIN_WIDTH = 80


def _spacing(style, opt, widget):
    if _PM_LABEL_SPACING is not None:
        try:
            value = style.pixelMetric(_PM_LABEL_SPACING, opt, widget)
            if value > 0:
                return value
        except Exception:
            pass
    return 6


def _indicator_size(widget, opt):
    style = widget.style()
    return (
        style.pixelMetric(_PM_INDICATOR_WIDTH, opt, widget),
        style.pixelMetric(_PM_INDICATOR_HEIGHT, opt, widget),
        _spacing(style, opt, widget),
    )


class _WrappingButton(object):
    """Mixin for QCheckBox / QRadioButton. sizeHint stays unwrapped."""

    def hasHeightForWidth(self):
        return True

    def minimumSizeHint(self):
        # A single line, not the height at the 80px minimum width, so the
        # settings page is not forced taller than its unwrapped labels and
        # a vertical scrollbar is not reserved at startup.
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        _iw, ih, _space = _indicator_size(self, opt)
        return QSize(_MIN_WIDTH, ih + 4)

    def heightForWidth(self, width):
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        iw, ih, space = _indicator_size(self, opt)
        text_w = max(20, int(width) - iw - space)
        flags = int(_WORD_WRAP | _ALIGN_LEFT | _ALIGN_VCENTER)
        br = self.fontMetrics().boundingRect(
            QRect(0, 0, text_w, 4000), flags, self.text())
        return max(ih, br.height()) + 4

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def _draw_indicator(self, painter, opt, rect):
        raise NotImplementedError

    def paintEvent(self, ev):
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        painter = QPainter(self)
        style = self.style()
        iw, ih, space = _indicator_size(self, opt)
        iy = max(0, (self.height() - ih) // 2)
        ind_rect = QRect(0, iy, iw, ih)
        self._draw_indicator(painter, opt, ind_rect)
        text_rect = QRect(iw + space, 0, max(0, self.width() - iw - space), self.height())
        style.drawItemText(
            painter, text_rect, int(_WORD_WRAP | _ALIGN_LEFT | _ALIGN_VCENTER),
            self.palette(), self.isEnabled(), self.text(), _WINDOW_TEXT)


class WrappingCheckBox(_WrappingButton, QCheckBox):
    def _draw_indicator(self, painter, opt, rect):
        opt.rect = rect
        opt.text = ""
        self.style().drawPrimitive(_PE_CHECK, opt, painter, self)


class WrappingRadioButton(_WrappingButton, QRadioButton):
    def _draw_indicator(self, painter, opt, rect):
        opt.rect = rect
        opt.text = ""
        self.style().drawPrimitive(_PE_RADIO, opt, painter, self)


def _checkbox_height_for_width(widget, width):
    """Height a checkbox or radio needs to draw its label at this width."""
    opt = QStyleOptionButton()
    widget.initStyleOption(opt)
    iw, ih, space = _indicator_size(widget, opt)
    text_w = max(20, int(width) - iw - space)
    flags = int(_WORD_WRAP | _ALIGN_LEFT | _ALIGN_VCENTER)
    bounds = widget.fontMetrics().boundingRect(
        QRect(0, 0, text_w, 4000), flags, widget.text() or "")
    return max(ih, bounds.height()) + 4


def _paint_wrapping_button(widget):
    """Draw the indicator and a word-wrapped label into the widget."""
    opt = QStyleOptionButton()
    widget.initStyleOption(opt)
    painter = QPainter(widget)
    style = widget.style()
    iw, ih, space = _indicator_size(widget, opt)
    iy = max(0, (widget.height() - ih) // 2)
    ind_rect = QRect(0, iy, iw, ih)
    opt.rect = ind_rect
    opt.text = ""
    if isinstance(widget, QRadioButton):
        element = _PE_RADIO
    else:
        element = _PE_CHECK
    style.drawPrimitive(element, opt, painter, widget)
    text_rect = QRect(iw + space, 0, max(0, widget.width() - iw - space), widget.height())
    style.drawItemText(
        painter, text_rect, int(_WORD_WRAP | _ALIGN_LEFT | _ALIGN_VCENTER),
        widget.palette(), widget.isEnabled(), widget.text() or "", _WINDOW_TEXT)


def _apply_wrap_height(widget):
    """Give the widget enough height to wrap, or a single line when it fits."""
    if widget.width() <= 1:
        return
    height = _checkbox_height_for_width(widget, widget.width())
    if widget.minimumHeight() != height:
        widget.setMinimumHeight(height)
        widget.updateGeometry()


class _WrapEventFilter(QObject):
    """Paint and height-for-width for checkboxes created as plain Qt widgets.

    Assigning __class__ on an existing QCheckBox does not change the C++
    vtable, so Qt never calls a Python paintEvent or heightForWidth. An
    event filter does run, and can both draw wrapped text and raise the
    widget's minimum height so the layout gives it a second line.
    """

    def eventFilter(self, obj, event):
        try:
            typ = event.type()
        except Exception:
            return False
        try:
            paint = QEvent.Type.Paint
            resize = QEvent.Type.Resize
            show = QEvent.Type.Show
        except AttributeError:
            paint = QEvent.Paint
            resize = QEvent.Resize
            show = QEvent.Show
        if typ == paint and isinstance(obj, (QCheckBox, QRadioButton)):
            _paint_wrapping_button(obj)
            return True
        if typ in (resize, show) and isinstance(obj, (QCheckBox, QRadioButton)):
            _apply_wrap_height(obj)
        return False


def enable_wrapping(widget):
    """Make an existing checkbox or radio wrap, without replacing it."""
    if not isinstance(widget, (QCheckBox, QRadioButton)):
        return widget
    if isinstance(widget, QRadioButton):
        widget.__class__ = WrappingRadioButton
    else:
        widget.__class__ = WrappingCheckBox
    if getattr(widget, "_krop_wrap_filter", None) is None:
        filt = _WrapEventFilter(widget)
        widget._krop_wrap_filter = filt
        widget.installEventFilter(filt)
    # An explicit minimum overrides QCheckBox.minimumSizeHint, which Qt
    # would still use (the C++ vtable is unchanged by the class swap).
    widget.setMinimumWidth(_MIN_WIDTH)
    try:
        ignored = QSizePolicy.Policy.Ignored
        preferred = QSizePolicy.Policy.Preferred
    except AttributeError:
        ignored = QSizePolicy.Ignored
        preferred = QSizePolicy.Preferred
    widget.setSizePolicy(ignored, preferred)
    widget.updateGeometry()
    return widget


class ShrinkableGroupBox(QGroupBox):
    """The title still drives sizeHint, but it is not a shrink floor."""

    def minimumSizeHint(self):
        hint = QGroupBox.minimumSizeHint(self)
        return QSize(_MIN_WIDTH, hint.height())


def enable_group_shrink(widget):
    if isinstance(widget, QGroupBox):
        widget.__class__ = ShrinkableGroupBox
        widget.setMinimumWidth(_MIN_WIDTH)
        try:
            ignored = QSizePolicy.Policy.Ignored
            preferred = QSizePolicy.Policy.Preferred
        except AttributeError:
            ignored = QSizePolicy.Ignored
            preferred = QSizePolicy.Preferred
        widget.setSizePolicy(ignored, preferred)
        widget.updateGeometry()
    return widget


class LeftPane(QWidget):
    """Splitter host for the settings tabs. Its own min width is small so the
    handle can move in; the tab inside is allowed to shrink because its
    horizontal policy is Ignored."""

    def __init__(self, child, min_width=_MIN_WIDTH, parent=None):
        QWidget.__init__(self, parent)
        self.setObjectName("leftPane")
        self._child = child
        self._min_width = int(min_width)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(child)

    def sizeHint(self):
        return self._child.sizeHint() if self._child is not None else QWidget.sizeHint(self)

    def minimumSizeHint(self):
        # Keep this short so a small screen can shrink the window; the tab
        # pages scroll inside a QScrollArea instead of forcing the height.
        return QSize(self._min_width, 200)

    def hasHeightForWidth(self):
        return True


class _PageScrollArea(QScrollArea):
    """Vertical scroller that keeps the page as wide as the viewport.

    Without this, a page whose C++ minimumSizeHint is still the unwrapped
    label width stays wider than the pane, and labels clip instead of wrap.
    """

    def resizeEvent(self, event):
        QScrollArea.resizeEvent(self, event)
        self.sync_page_width()

    def showEvent(self, event):
        QScrollArea.showEvent(self, event)
        self.sync_page_width()

    def sync_page_width(self):
        page = self.widget()
        if page is None:
            return
        width = self.viewport().width()
        if width <= 0:
            return
        if page.minimumWidth() != width or page.maximumWidth() != width:
            page.setMinimumWidth(width)
            page.setMaximumWidth(width)
            page.updateGeometry()


def wrap_tab_pages_for_scroll(tab):
    """Let each settings page scroll so the window can shrink to the screen."""
    current = tab.currentIndex()
    try:
        no_frame = QFrame.Shape.NoFrame
    except AttributeError:
        no_frame = QFrame.NoFrame
    try:
        off = Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        as_needed = Qt.ScrollBarPolicy.ScrollBarAsNeeded
    except AttributeError:
        off = Qt.ScrollBarAlwaysOff
        as_needed = Qt.ScrollBarAsNeeded
    for i in range(tab.count()):
        page = tab.widget(i)
        if page is None or isinstance(page, QScrollArea):
            continue
        title = tab.tabText(i)
        icon = tab.tabIcon(i)
        tip = tab.tabToolTip(i)
        scroll = _PageScrollArea()
        scroll.setObjectName((page.objectName() or "tabPage") + "Scroll")
        scroll.setFrameShape(no_frame)
        scroll.setHorizontalScrollBarPolicy(off)
        scroll.setVerticalScrollBarPolicy(as_needed)
        scroll.setWidgetResizable(True)
        tab.removeTab(i)
        scroll.setWidget(page)
        tab.insertTab(i, scroll, icon, title)
        if tip:
            tab.setTabToolTip(i, tip)
        scroll.sync_page_width()
    if 0 <= current < tab.count():
        tab.setCurrentIndex(current)


def _is_tab_or_scroll_chrome(widget):
    """Stacked, scroll, and tab internals are already in the tab frame."""
    name = widget.objectName() or ""
    if name in ("qt_scrollarea_viewport", "qt_tabwidget_stackedwidget"):
        return True
    return isinstance(widget, (QStackedWidget, QScrollArea, QTabWidget))


def _layout_chrome(widget, ancestor):
    """Horizontal layout margins and group-box insets up to ancestor."""
    extra = 0
    current = widget
    while current is not None and current is not ancestor:
        parent = current.parentWidget()
        if parent is None:
            break
        if not _is_tab_or_scroll_chrome(parent):
            if isinstance(parent, QGroupBox):
                extra += _group_box_inset(parent)
            layout = parent.layout()
            if layout is not None:
                try:
                    in_layout = layout.indexOf(current) != -1
                except Exception:
                    in_layout = True
                if in_layout:
                    margins = layout.contentsMargins()
                    extra += margins.left() + margins.right()
        current = parent
    if isinstance(ancestor, QTabWidget):
        extra += _tab_frame_inset(ancestor)
    return extra


def _scrollbar_extent(widget):
    style = widget.style()
    try:
        metric = QStyle.PixelMetric.PM_ScrollBarExtent
    except AttributeError:
        metric = QStyle.PM_ScrollBarExtent
    try:
        value = style.pixelMetric(metric, None, widget)
    except Exception:
        value = 0
    return max(0, int(value or 0))


def _group_box_inset(group):
    """Horizontal pixels a group box keeps outside its contents rect."""
    opt = QStyleOptionGroupBox()
    group.initStyleOption(opt)
    hint = group.sizeHint()
    width = max(int(hint.width()), 400)
    height = max(int(hint.height()), 80)
    opt.rect = QRect(0, 0, width, height)
    inner = QRect()
    try:
        control = QStyle.ComplexControl.CC_GroupBox
        sub = QStyle.SubControl.SC_GroupBoxContents
    except AttributeError:
        control = QStyle.CC_GroupBox
        sub = QStyle.SC_GroupBoxContents
    try:
        inner = group.style().subControlRect(control, opt, sub, group)
    except Exception:
        inner = QRect()
    if inner.isValid() and inner.width() > 0:
        return max(0, width - inner.width())
    cr = group.contentsRect()
    if cr.isValid() and group.width() > 0 and cr.width() > 0:
        return max(0, int(group.width()) - int(cr.width()))
    try:
        metric = QStyle.PixelMetric.PM_DefaultFrameWidth
    except AttributeError:
        metric = QStyle.PM_DefaultFrameWidth
    try:
        frame = group.style().pixelMetric(metric, opt, group)
    except Exception:
        frame = 2
    return max(0, int(frame or 2) * 2 + 8)


def _tab_frame_inset(tab):
    """Frame around the tab pages, not including a scrollbar."""
    style = tab.style()
    try:
        metric = QStyle.PixelMetric.PM_DefaultFrameWidth
    except AttributeError:
        metric = QStyle.PM_DefaultFrameWidth
    try:
        frame = style.pixelMetric(metric, None, tab)
    except Exception:
        frame = 0
    return max(0, int(frame or 0) * 2)


def _checkbox_row_width(widget):
    """Unwrapped width of a checkbox or radio, including its indicator."""
    opt = QStyleOptionButton()
    widget.initStyleOption(opt)
    iw, _ih, space = _indicator_size(widget, opt)
    text = widget.fontMetrics().horizontalAdvance(widget.text() or "")
    return iw + space + text + 4


def _control_is_wrapped(widget):
    """True when a checkbox or radio label uses more than one line."""
    opt = QStyleOptionButton()
    widget.initStyleOption(opt)
    iw, _ih, space = _indicator_size(widget, opt)
    text_w = max(0, int(widget.width()) - iw - space)
    flags = int(_WORD_WRAP | _ALIGN_LEFT | _ALIGN_VCENTER)
    bounds = widget.fontMetrics().boundingRect(
        QRect(0, 0, text_w, 4000), flags, widget.text() or "")
    return bounds.height() > widget.fontMetrics().height() + 2


def _settings_page(tab, index):
    """The inner page for a settings tab, unwrapping a scroll area."""
    page = tab.widget(index)
    if isinstance(page, QScrollArea):
        inner = page.widget()
        if inner is not None:
            return inner
    return page


def basic_settings_page(tab):
    """The Basic settings page, or the first page if it is not named."""
    for index in range(tab.count()):
        if tab.tabText(index).strip().lower() == "basic":
            return _settings_page(tab, index)
    if tab.count():
        return _settings_page(tab, 0)
    return None


def preferred_left_panel_width(tab, page=None):
    """Startup width that fits the Basic tab's labels unwrapped.

    Advanced and Help labels may wrap if the panel is this narrow. Counts
    the checkbox indicator, group-box frames, and the page and tab
    margins. Unused stacked-widget and scroll-area margins are skipped,
    and a vertical scrollbar is reserved only when one is actually shown.
    Help paragraphs that are meant to wrap are not used as a width floor.
    The splitter can still be dragged narrower afterwards, and labels
    then wrap instead of clipping.
    """
    if page is None:
        page = basic_settings_page(tab)
    root = page if page is not None else tab
    widths = []
    for widget in root.findChildren(QCheckBox) + root.findChildren(QRadioButton):
        widths.append(_checkbox_row_width(widget) + _layout_chrome(widget, tab))
    for group in root.findChildren(QGroupBox):
        title = (group.title() or "").strip()
        if title:
            title_w = group.fontMetrics().horizontalAdvance(title) + 16
            widths.append(title_w + _layout_chrome(group, tab))
    for label in root.findChildren(QLabel):
        if label.wordWrap() or not (label.text() or "").strip():
            continue
        widths.append(label.sizeHint().width() + _layout_chrome(label, tab))
    if not widths:
        widths.append(tab.sizeHint().width())
    width = max(widths)
    # Reserve a bar only when one is actually shown. The page sizeHint is
    # often inflated by wrapped minimum heights, so it is not a reliable
    # signal that the pane will scroll.
    scroll = _page_scroll_area(page)
    if scroll is not None:
        bar = scroll.verticalScrollBar()
        try:
            shown = bar is not None and bar.isVisible() and bar.maximum() > 0
        except Exception:
            shown = False
        if shown:
            bar_w = int(bar.sizeHint().width() or 0)
            width += max(bar_w, _scrollbar_extent(tab))
    return width


def _page_scroll_area(page):
    """The QScrollArea that hosts a settings page, if any."""
    current = page
    while current is not None:
        if isinstance(current, QScrollArea):
            return current
        current = current.parentWidget()
    return None


def available_screen_geometry(widget):
    """Usable area of the screen the widget will open on."""
    screen = None
    app = QApplication.instance()
    if widget is not None:
        try:
            screen = widget.screen()
        except Exception:
            screen = None
        if screen is None and app is not None:
            try:
                pos = widget.frameGeometry().topLeft()
            except Exception:
                pos = widget.pos()
            try:
                screen = app.screenAt(pos)
            except Exception:
                screen = None
    if screen is None and app is not None:
        screen = app.primaryScreen()
    if screen is None:
        return None
    try:
        geo = screen.availableGeometry()
    except Exception:
        return None
    return geo


def fit_window_to_screen(window):
    """Shrink an oversized window and move it back onto the available screen.

    Uses the screen's available geometry, so a saved size taller or wider
    than the display is reduced, and a saved position that is off-screen
    is pulled back. Returns True if the geometry was changed.
    """
    avail = available_screen_geometry(window)
    if avail is None or not avail.isValid() or avail.width() < 50 or avail.height() < 50:
        return False
    frame = window.frameGeometry()
    if frame.width() < 1 or frame.height() < 1:
        frame = window.geometry()
    width = min(max(int(frame.width()), 1), int(avail.width()))
    height = min(max(int(frame.height()), 1), int(avail.height()))
    x = int(frame.x())
    y = int(frame.y())
    if x + width > avail.x() + avail.width():
        x = avail.x() + avail.width() - width
    if y + height > avail.y() + avail.height():
        y = avail.y() + avail.height() - height
    if x < avail.x():
        x = avail.x()
    if y < avail.y():
        y = avail.y()
    if (frame.x() == x and frame.y() == y
            and frame.width() == width and frame.height() == height):
        return False
    # An explicit minimum from a tall size hint would ignore this shrink.
    if window.minimumWidth() > width or window.minimumHeight() > height:
        window.setMinimumSize(min(max(window.minimumWidth(), 100), width),
                              min(max(window.minimumHeight(), 100), height))
    dx = window.geometry().x() - frame.x()
    dy = window.geometry().y() - frame.y()
    dw = frame.width() - window.width()
    dh = frame.height() - window.height()
    if dw < 0:
        dw = 0
    if dh < 0:
        dh = 0
    window.setGeometry(x + dx, y + dy, max(100, width - dw), max(100, height - dh))
    return True


def _rect(r):
    return {"x": int(r.x()), "y": int(r.y()), "width": int(r.width()), "height": int(r.height())}


def _widget_text(widget):
    if isinstance(widget, QGroupBox):
        return widget.title() or ""
    if hasattr(widget, "text"):
        return widget.text() or ""
    return ""


def _sibling_overlaps(widget):
    """Visible same-parent siblings whose geometry overlaps this widget."""
    parent = widget.parentWidget()
    if parent is None:
        return []
    rect = widget.geometry()
    found = []
    for sibling in parent.children():
        if sibling is widget or not isinstance(sibling, QWidget):
            continue
        if not sibling.isVisible():
            continue
        if sibling.parentWidget() is not parent:
            continue
        inter = rect.intersected(sibling.geometry())
        if inter.width() > 8 and inter.height() > 8:
            found.append({
                "object_name": sibling.objectName() or "",
                "text": _widget_text(sibling),
                "x": int(inter.x()),
                "y": int(inter.y()),
                "width": int(inter.width()),
                "height": int(inter.height()),
            })
    return found


def left_panel_layout_report(window):
    """Snapshot of window, screen, splitter, and left-panel control layout."""
    tab = window.ui.tabWidget
    splitter = window.ui.splitter
    pane = splitter.widget(0)
    pref = preferred_left_panel_width(tab)
    sizes = [int(s) for s in splitter.sizes()]
    geo = window.geometry()
    frame = window.frameGeometry()
    avail = available_screen_geometry(window)
    fits = True
    if avail is not None and avail.isValid():
        fits = (
            frame.x() >= avail.x() - 1
            and frame.y() >= avail.y() - 1
            and frame.x() + frame.width() <= avail.x() + avail.width() + 1
            and frame.y() + frame.height() <= avail.y() + avail.height() + 1
        )
    controls = []
    kinds = (
        (QCheckBox, "checkbox"),
        (QRadioButton, "radio"),
        (QLabel, "label"),
        (QGroupBox, "group"),
    )
    for typ, kind in kinds:
        for widget in tab.findChildren(typ):
            text = _widget_text(widget)
            if kind == "label" and not (text or "").strip():
                continue
            if kind == "checkbox" or kind == "radio":
                need = _checkbox_row_width(widget)
            elif kind == "group":
                title = (text or "").strip()
                need = widget.fontMetrics().horizontalAdvance(title) + 16 if title else 0
            else:
                need = int(widget.sizeHint().width())
            actual = int(widget.width())
            hint = int(widget.sizeHint().width())
            visible = bool(widget.isVisible())
            wrapped = False
            clipped = False
            if visible and kind in ("checkbox", "radio"):
                wrapped = _control_is_wrapped(widget)
                # Narrower than the unwrapped text is not clipped if the
                # label wrapped onto more lines and the height is enough.
                need_h = _checkbox_height_for_width(widget, actual) if actual > 0 else 0
                clipped = actual + 2 < need and int(widget.height()) + 2 < need_h
            elif visible and kind == "label":
                if widget.wordWrap():
                    wrapped = True
                else:
                    clipped = actual + 2 < hint
            elif visible and kind == "group":
                clipped = actual + 2 < need
            overlaps = _sibling_overlaps(widget) if visible else []
            controls.append({
                "kind": kind,
                "object_name": widget.objectName() or "",
                "text": text,
                "visible": visible,
                "size_hint_width": hint,
                "actual_width": actual,
                "needed_width": int(need),
                "wrapped": wrapped,
                "clipped": clipped,
                "overlaps": overlaps,
            })
    all_overlaps = []
    for item in controls:
        for other in item["overlaps"]:
            all_overlaps.append({
                "text": item["text"],
                "object_name": item["object_name"],
                "other": other,
            })
    actual_panel = 0
    if pane is not None and pane.width() > 0:
        actual_panel = int(pane.width())
    elif sizes:
        actual_panel = sizes[0]
    return {
        "window": {
            "x": int(geo.x()),
            "y": int(geo.y()),
            "width": int(geo.width()),
            "height": int(geo.height()),
            "frame": _rect(frame),
        },
        "available": _rect(avail) if avail is not None else None,
        "fits_screen": bool(fits),
        "splitter": sizes,
        "left_panel": {
            "needed": int(pref),
            "actual": actual_panel,
            "tab": int(tab.width()),
            "tab_index": int(tab.currentIndex()),
            "tab_name": tab.tabText(tab.currentIndex()) if tab.count() else "",
        },
        "analysis_panel": _analysis_panel_layout(window),
        "controls": controls,
        "overlaps": all_overlaps,
    }


def _analysis_panel_layout(window):
    """Needed versus actual width of the Analysis dock, and whether it still scrolls sideways."""
    panel = getattr(window, "analysisPanel", None)
    if panel is None:
        return None
    needed = 0
    try:
        needed = int(panel.needed_width())
    except Exception:
        needed = 0
    scrolling = False
    try:
        bar = panel.tree.horizontalScrollBar()
        scrolling = bool(bar is not None and bar.isVisible() and bar.maximum() > 0)
    except Exception:
        scrolling = False
    return {
        "needed": needed,
        "actual": int(panel.width() or 0),
        "visible": bool(panel.isVisible()),
        "horizontal_scroll": scrolling,
    }


# Spin and combo boxes default to WheelFocus, so a scroll over the Advanced
# tab can bump a value (Cleanup Passes is an easy one to hit). StrongFocus
# plus this filter ignore an unfocused wheel and pass it to the tab scroller.

_WHEEL_WIDGETS = (QSpinBox, QDoubleSpinBox, QComboBox)


def _strong_focus():
    try:
        return Qt.FocusPolicy.StrongFocus
    except AttributeError:
        return Qt.StrongFocus


def _wheel_event_type():
    try:
        return QEvent.Type.Wheel
    except AttributeError:
        return QEvent.Wheel


def _child_added_event_type():
    try:
        return QEvent.Type.ChildAdded
    except AttributeError:
        return QEvent.ChildAdded


def wheel_control(widget):
    """Return the spin or combo that owns widget, or None."""
    current = widget
    while current is not None:
        if isinstance(current, _WHEEL_WIDGETS):
            return current
        current = current.parentWidget() if isinstance(current, QWidget) else None
    return None


def _scroll_area_of(widget):
    current = widget
    while current is not None:
        if isinstance(current, QAbstractScrollArea):
            return current
        current = current.parentWidget()
    return None


class _UnfocusedWheelFilter(QObject):
    """Ignore wheel events on an unfocused spin or combo so the panel scrolls."""

    def eventFilter(self, obj, event):
        etype = event.type()
        if etype == _child_added_event_type():
            child = event.child()
            if isinstance(child, QWidget):
                protect_wheel_widgets(child, filter_obj=self)
            return False
        if etype != _wheel_event_type():
            return False
        control = wheel_control(obj)
        if control is None or control.hasFocus():
            return False
        scroll = _scroll_area_of(control)
        viewport = scroll.viewport() if scroll is not None else None
        if viewport is not None and obj is not viewport and obj is not scroll:
            QApplication.sendEvent(viewport, event)
        return True


def protect_wheel_widgets(root, filter_obj=None):
    """Give left-panel spins and combos StrongFocus, and ignore an unfocused wheel.

    The filter is kept alive on root as _unfocused_wheel_filter. New children
    added later (for example, Cleanup fields) are protected the same way.
    """
    if root is None:
        return filter_obj
    if filter_obj is None:
        filter_obj = getattr(root, "_unfocused_wheel_filter", None)
        if filter_obj is None:
            filter_obj = _UnfocusedWheelFilter(root)
            root._unfocused_wheel_filter = filter_obj
            root.installEventFilter(filter_obj)
    policy = _strong_focus()
    widgets = []
    if isinstance(root, _WHEEL_WIDGETS):
        widgets.append(root)
    if isinstance(root, QWidget):
        widgets.extend(root.findChildren(QSpinBox))
        widgets.extend(root.findChildren(QDoubleSpinBox))
        widgets.extend(root.findChildren(QComboBox))
    seen = set()
    for widget in widgets:
        marker = id(widget)
        if marker in seen:
            continue
        seen.add(marker)
        widget.setFocusPolicy(policy)
        widget.installEventFilter(filter_obj)
        for child in widget.findChildren(QWidget):
            child.installEventFilter(filter_obj)
    return filter_obj

