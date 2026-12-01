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
        return QSize(_MIN_WIDTH, self.heightForWidth(_MIN_WIDTH))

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


def enable_wrapping(widget):
    """Make an existing checkbox or radio wrap, without replacing it."""
    if isinstance(widget, QRadioButton):
        widget.__class__ = WrappingRadioButton
    elif isinstance(widget, QCheckBox):
        widget.__class__ = WrappingCheckBox
    else:
        return widget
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
        height = self.sizeHint().height()
        return QSize(self._min_width, height)

    def hasHeightForWidth(self):
        return True


def _layout_chrome(widget, ancestor):
    """Horizontal layout margins between widget and ancestor (exclusive)."""
    extra = 0
    current = widget
    while current is not None and current is not ancestor:
        parent = current.parentWidget()
        if parent is None:
            break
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


def preferred_left_panel_width(tab):
    """Startup width that fits every control label unwrapped.

    Includes group and page margins and the vertical scrollbar, so the
    first layout does not wrap or grow a horizontal scrollbar. Help
    paragraphs that are meant to wrap are not used as a width floor.
    The splitter can still be dragged narrower afterwards.
    """
    widths = [tab.sizeHint().width()]
    for index in range(tab.count()):
        page = tab.widget(index)
        if page is not None:
            widths.append(page.sizeHint().width() + _layout_chrome(page, tab))
    for widget in tab.findChildren(QCheckBox) + tab.findChildren(QRadioButton):
        widths.append(widget.sizeHint().width() + _layout_chrome(widget, tab))
    for group in tab.findChildren(QGroupBox):
        widths.append(group.sizeHint().width() + _layout_chrome(group, tab))
    for label in tab.findChildren(QLabel):
        if label.wordWrap() or not (label.text() or "").strip():
            continue
        widths.append(label.sizeHint().width() + _layout_chrome(label, tab))
    return max(widths) + _scrollbar_extent(tab)
