"""Native vs Qt file-dialog selection, without a GUI."""
import os, subprocess, sys
from krop.filedialog import qt_file_dialog_requested, use_native_file_dialog


def test_native_only_on_mac_cocoa():
    assert use_native_file_dialog("cocoa", "darwin", force_qt=False) is True
    assert use_native_file_dialog("cocoa", "darwin", force_qt=True) is False
    assert use_native_file_dialog("xcb", "darwin", force_qt=False) is False
    assert use_native_file_dialog("cocoa", "linux", force_qt=False) is False
    assert use_native_file_dialog("xcb", "linux", force_qt=False) is False
    assert use_native_file_dialog("windows", "win32", force_qt=False) is False
    assert use_native_file_dialog("", "darwin", force_qt=False) is False


def test_qt_file_dialog_env():
    assert qt_file_dialog_requested({}) is False
    assert qt_file_dialog_requested({"KROPPY_QT_FILE_DIALOG": "1"}) is True
    assert qt_file_dialog_requested({"KROPPY_QT_FILE_DIALOG": "true"}) is True
    assert qt_file_dialog_requested({"KROPPY_QT_FILE_DIALOG": "YES"}) is True
    assert qt_file_dialog_requested({"KROPPY_QT_FILE_DIALOG": "on"}) is True
    assert qt_file_dialog_requested({"KROPPY_QT_FILE_DIALOG": "0"}) is False
    assert qt_file_dialog_requested({"KROPPY_QT_FILE_DIALOG": "false"}) is False
    assert qt_file_dialog_requested({"KROPPY_QT_FILE_DIALOG": ""}) is False


def test_help_lists_qt_file_dialog():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=root)
    result = subprocess.run(
        [sys.executable, "-m", "krop", "--help"],
        env=env, capture_output=True, text=True, check=True)
    assert "--qt-file-dialog" in result.stdout
    assert "KROPPY_QT_FILE_DIALOG" in result.stdout


def _wait_for_files(qapp, dlg, expected, timeout=4.0):
    import time
    from krop.filedialog import visible_file_names
    deadline = time.time() + timeout
    names = []
    while time.time() < deadline:
        refresh = getattr(dlg, "_kroppy_refresh_files", None)
        if refresh:
            refresh()
        qapp.processEvents()
        names = visible_file_names(dlg)
        if all(name in names for name in expected):
            return names
        time.sleep(0.05)
    return names


def test_qt_open_dialog_sorts_newest_and_filters(qapp, tmp_path):
    """The Qt Open dialog lists newest files first and filters as you type."""
    import os
    from krop.filedialog import configure_qt_open_dialog, visible_file_names
    from krop.qt import QFileDialog, QCheckBox

    folder = tmp_path / "pdfs"
    folder.mkdir()
    older = folder / "alpha-old.pdf"
    newer = folder / "zeta-new.pdf"
    upper = folder / "MEMO.PDF"
    notes = folder / "notes.txt"
    older.write_bytes(b"%PDF-1.1\n%\n")
    newer.write_bytes(b"%PDF-1.1\n%\n")
    upper.write_bytes(b"%PDF-1.1\n%\n")
    notes.write_text("not a pdf")
    os.utime(older, (1_700_000_000, 1_700_000_000))
    os.utime(upper, (1_750_000_000, 1_750_000_000))
    os.utime(newer, (1_800_000_000, 1_800_000_000))

    dlg = QFileDialog(
        None, "Open PDF", str(folder),
        "PDF Files (*.pdf *.PDF);;All Files (*)")
    widgets = configure_qt_open_dialog(
        dlg, recover_checked=True,
        recover_text="Show existing crop boxes as editable selections (open at full page size)")
    dlg.show()
    qapp.processEvents()
    names = _wait_for_files(qapp, dlg, ["alpha-old.pdf", "zeta-new.pdf", "MEMO.PDF"])
    assert "zeta-new.pdf" in names
    assert "alpha-old.pdf" in names
    assert "MEMO.PDF" in names
    assert names.index("zeta-new.pdf") < names.index("MEMO.PDF") < names.index("alpha-old.pdf")
    # The default PDF filter hides All Files entries.
    assert "notes.txt" not in names

    filters = " ".join(dlg.nameFilters()) if hasattr(dlg, "nameFilters") else dlg.nameFilter()
    assert "*.pdf" in filters and "*.PDF" in filters
    assert "All Files" in filters or "(*)" in filters

    check = widgets["checkbox"]
    assert isinstance(check, QCheckBox)
    assert check.isChecked()
    assert "recover" in check.text().lower() or "crop" in check.text().lower()

    search = widgets["search"]
    search.setText("zeta")
    qapp.processEvents()
    dlg._kroppy_refresh_files()
    qapp.processEvents()
    filtered = visible_file_names(dlg)
    assert "zeta-new.pdf" in filtered
    assert "alpha-old.pdf" not in filtered
    assert "MEMO.PDF" not in filtered

    search.setText("MEMO")
    qapp.processEvents()
    dlg._kroppy_refresh_files()
    qapp.processEvents()
    filtered = visible_file_names(dlg)
    assert "MEMO.PDF" in filtered
    assert "zeta-new.pdf" not in filtered

    search.setText("")
    qapp.processEvents()
    dlg._kroppy_refresh_files()
    qapp.processEvents()
    restored = visible_file_names(dlg)
    assert "zeta-new.pdf" in restored and "alpha-old.pdf" in restored
    dlg.close()
