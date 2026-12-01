"""Help > View Changelog reads the shipped changelog file."""
import os
import re

from krop.changelog import (
    dates_newest_first,
    find_changelog,
    format_date,
    load_changelog_html,
    parse_changelog,
    read_changelog,
)


def test_changelog_file_is_in_the_repo():
    path = find_changelog()
    assert path and os.path.isfile(path)
    assert os.path.basename(path) == "CHANGELOG.md"


def test_changelog_is_grouped_by_date_newest_first():
    days = parse_changelog(read_changelog())
    assert days, "changelog has no dated entries"
    assert dates_newest_first(days)
    assert days[0]["date"] >= "2026-12-01"
    assert days[-1]["date"] == "2026-11-03"
    assert any("Trim Margins on all pages" in item for item in days[-1]["features"])
    latest = " ".join(days[0]["fixes"] + days[0]["features"]).lower()
    assert "skip" in latest and "re-detect" in latest
    kinds = []
    for day in days:
        if day["features"]:
            kinds.append("features")
        if day["fixes"]:
            kinds.append("fixes")
    assert "features" in kinds and "fixes" in kinds
    blob = read_changelog().lower()
    assert "grokbot" not in blob
    assert "cursor agent" not in blob


def test_changelog_html_uses_plain_dates():
    html, err = load_changelog_html()
    assert not err
    assert format_date("2026-12-01") == "1 December 2026"
    assert "1 December 2026" in html
    assert "3 November 2026" in html
    assert "<b>Features</b>" in html
    assert "<b>Bug Fixes</b>" in html


def test_help_menu_has_view_changelog(window):
    help_action = [a for a in window.menuBar().actions() if "Help" in a.text()]
    assert help_action
    texts = [a.text() for a in help_action[0].menu().actions()]
    assert "About kroppy" in texts
    assert "View Changelog" in texts


def test_view_changelog_dialog_shows_entries(window, qapp):
    from krop.qt import QApplication, QDialog, QTextBrowser, QTimer

    seen = []

    def close_box():
        boxes = [
            w for w in QApplication.topLevelWidgets()
            if isinstance(w, QDialog) and "Changelog" in (w.windowTitle() or "")
        ]
        if not boxes:
            QTimer.singleShot(20, close_box)
            return
        box = boxes[0]
        browsers = box.findChildren(QTextBrowser)
        seen.append(browsers[0].toPlainText() if browsers else "")
        box.close()

    QTimer.singleShot(0, close_box)
    window.slotChangelog()
    assert seen, "Changelog dialog did not appear"
    text = seen[0]
    assert "1 December 2026" in text
    assert re.search(r"Features", text)
    assert re.search(r"Bug Fixes", text)
    assert "skip" in text.lower()
