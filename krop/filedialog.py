# -*- coding: utf-8 -*-
"""Choose the native or Qt file dialog for Open.

The Qt dialog (Linux, and macOS with --qt-file-dialog) lists files
newest-modified first and has a search box. The native macOS dialog
is left unchanged; it cannot host the recover-crops checkbox or a
custom filter field.
"""


def use_native_file_dialog(platform_name, sys_platform, force_qt=False):
    """Return True when Open should use the platform's native file dialog.

    Native is used only on macOS when Qt is running its Cocoa plugin
    (not, for example, under QT_QPA_PLATFORM=xcb). force_qt, set by
    --qt-file-dialog or KROPPY_QT_FILE_DIALOG, keeps the Qt dialog.
    """
    if force_qt:
        return False
    return sys_platform == "darwin" and platform_name == "cocoa"


def qt_file_dialog_requested(env=None):
    """Return True if KROPPY_QT_FILE_DIALOG requests the Qt file dialog."""
    if env is None:
        import os
        env = os.environ
    val = str(env.get("KROPPY_QT_FILE_DIALOG", "")).strip().lower()
    return val in ("1", "true", "yes", "on")


PDF_OPEN_FILTER = "PDF Files (*.pdf *.PDF);;All Files (*)"

# QFileSystemModel column 3 is Date Modified.
_DATE_COLUMN = 3


def configure_qt_open_dialog(dlg, recover_checked=True, recover_text=None):
    """Set up a non-native Open dialog: recover checkbox, newest first, search.

    Returns a dict with the recover ``checkbox`` and the ``search`` field.
    """
    from krop.qt import (
        QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QWidget,
    )
    try:
        existing = QFileDialog.FileMode.ExistingFile
        dont_native = QFileDialog.Option.DontUseNativeDialog
        detail = QFileDialog.ViewMode.Detail
    except AttributeError:
        existing = QFileDialog.ExistingFile
        dont_native = QFileDialog.DontUseNativeDialog
        detail = QFileDialog.Detail
    dlg.setFileMode(existing)
    dlg.setOption(dont_native, True)
    dlg.setViewMode(detail)

    search = QLineEdit(dlg)
    search.setObjectName("fileSearch")
    search.setPlaceholderText("Search files")
    search.setClearButtonEnabled(True)
    search.setToolTip("Narrow the file list as you type. Folders stay visible.")
    row = QWidget(dlg)
    row.setObjectName("fileSearchRow")
    box = QHBoxLayout(row)
    box.setContentsMargins(0, 0, 0, 0)
    box.addWidget(QLabel("Search:", row))
    box.addWidget(search)

    check = QCheckBox(
        recover_text
        or "Show existing crop boxes as editable selections (open at full page size)",
        dlg)
    check.setObjectName("recoverCrops")
    check.setChecked(bool(recover_checked))

    lay = dlg.layout()
    for widget in (row, check):
        try:
            lay.addWidget(widget, lay.rowCount(), 0, 1, -1)
        except TypeError:
            lay.addWidget(widget)

    def refresh():
        sort_files_by_date(dlg)
        filter_file_list(dlg, search.text())

    search.textChanged.connect(lambda _t: filter_file_list(dlg, search.text()))
    try:
        dlg.directoryEntered.connect(lambda _p: refresh())
    except Exception:
        pass
    try:
        from krop.qt import QTimer
        QTimer.singleShot(0, refresh)
    except Exception:
        refresh()
    dlg._kroppy_refresh_files = refresh
    return {"checkbox": check, "search": search}


def _descending():
    from krop.qt import Qt
    try:
        return Qt.SortOrder.DescendingOrder
    except AttributeError:
        return Qt.DescendingOrder


def _file_views(dlg):
    """File list/tree views, excluding the places sidebar."""
    from krop.qt import QListView, QTreeView
    views = []
    for view in list(dlg.findChildren(QTreeView)) + list(dlg.findChildren(QListView)):
        name = (view.objectName() or "").lower()
        if "sidebar" in name or "places" in name:
            continue
        model = view.model()
        if model is None:
            continue
        if name in ("listview", "treeview", "fileview"):
            views.append(view)
            continue
        if model.columnCount() >= 4:
            views.append(view)
    return views


def sort_files_by_date(dlg):
    """Sort the file pane so the newest modified file is first."""
    from krop.qt import QTreeView
    order = _descending()
    for view in _file_views(dlg):
        model = view.model()
        if hasattr(view, "setSortingEnabled"):
            try:
                view.setSortingEnabled(True)
            except Exception:
                pass
        if isinstance(view, QTreeView) or hasattr(view, "sortByColumn"):
            try:
                view.sortByColumn(_DATE_COLUMN, order)
            except Exception:
                pass
            header = getattr(view, "header", lambda: None)()
            if header is not None:
                try:
                    header.setSortIndicator(_DATE_COLUMN, order)
                    header.setSortIndicatorShown(True)
                except Exception:
                    pass
        elif model is not None and hasattr(model, "sort"):
            try:
                model.sort(_DATE_COLUMN, order)
            except Exception:
                pass


def _index_name(model, index):
    from krop.qt import Qt
    try:
        role = Qt.ItemDataRole.DisplayRole
    except AttributeError:
        role = Qt.DisplayRole
    value = model.data(index, role)
    return "" if value is None else str(value)


def _row_is_dir(view, model, index):
    from krop.qt import QFileSystemModel
    source, src_index = model, index
    while hasattr(source, "sourceModel") and source.sourceModel() is not None:
        try:
            src_index = source.mapToSource(src_index)
            source = source.sourceModel()
        except Exception:
            break
    if isinstance(source, QFileSystemModel):
        try:
            return bool(source.isDir(src_index))
        except Exception:
            return False
    info = getattr(source, "fileInfo", lambda _i: None)(src_index)
    if info is not None and hasattr(info, "isDir"):
        try:
            return bool(info.isDir())
        except Exception:
            return False
    return False


def filter_file_list(dlg, text):
    """Hide files whose names do not contain text. Folders stay visible."""
    from krop.qt import QListView, QTreeView
    needle = (text or "").strip().lower()
    for view in _file_views(dlg):
        model = view.model()
        parent = view.rootIndex()
        rows = model.rowCount(parent)
        for row in range(rows):
            index = model.index(row, 0, parent)
            name = _index_name(model, index)
            hide = bool(needle) and needle not in name.lower() and not _row_is_dir(view, model, index)
            try:
                if isinstance(view, QTreeView):
                    view.setRowHidden(row, parent, hide)
                else:
                    view.setRowHidden(row, hide)
            except Exception:
                pass


def visible_file_names(dlg):
    """Names of currently visible file (not directory) rows, top to bottom."""
    names = []
    seen = set()
    from krop.qt import QTreeView
    for view in _file_views(dlg):
        model = view.model()
        parent = view.rootIndex()
        for row in range(model.rowCount(parent)):
            index = model.index(row, 0, parent)
            name = _index_name(model, index)
            if not name or name in seen:
                continue
            if _row_is_dir(view, model, index):
                continue
            hidden = False
            try:
                if isinstance(view, QTreeView):
                    hidden = view.isRowHidden(row, parent)
                else:
                    hidden = view.isRowHidden(row)
            except Exception:
                hidden = False
            if hidden:
                continue
            names.append(name)
            seen.add(name)
        if names:
            break
    return names
