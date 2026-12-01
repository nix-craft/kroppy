"""Help > View Changelog reads the shipped changelog file."""
import os
import re

from krop.changelog import (
    dates_newest_first,
    find_changelog,
    format_date,
    iter_entries,
    load_changelog_html,
    parse_changelog,
    read_changelog,
)


def test_changelog_file_is_in_the_repo():
    path = find_changelog()
    assert path and os.path.isfile(path)
    assert os.path.basename(path) == "CHANGELOG.md"


def test_changelog_is_one_newest_first_list():
    text = read_changelog()
    days = parse_changelog(text)
    assert days, "changelog has no dated entries"
    assert dates_newest_first(days)
    assert days[0]["date"] >= "2026-12-01"
    assert days[-1]["date"] == "2026-11-03"
    assert "### Features" not in text
    assert "### Bug Fixes" not in text
    entries = iter_entries(days)
    assert entries
    assert all(item["kind"] in ("feature", "fix") for item in entries)
    assert all(item["text"] for item in entries)
    assert any("Trim Margins on all pages" in item["text"] for item in entries if item["date"] == "2026-11-03")
    latest = " ".join(item["text"] for item in days[0]["entries"]).lower()
    assert "skip" in latest and "re-detect" in latest
    kinds = [item["kind"] for item in entries]
    assert "feature" in kinds and "fix" in kinds
    # Features and fixes are intermixed, not split into type sections.
    first_mixed_day = next(
        day for day in days
        if any(e["kind"] == "feature" for e in day["entries"])
        and any(e["kind"] == "fix" for e in day["entries"])
    )
    kinds_in_day = [e["kind"] for e in first_mixed_day["entries"]]
    first_fix = kinds_in_day.index("fix")
    first_feature = kinds_in_day.index("feature")
    last_feature = len(kinds_in_day) - 1 - kinds_in_day[::-1].index("feature")
    last_fix = len(kinds_in_day) - 1 - kinds_in_day[::-1].index("fix")
    assert first_fix < last_feature or first_feature < last_fix
    blob = text.lower()
    assert "grokbot" not in blob
    assert "cursor agent" not in blob


def test_changelog_html_uses_plain_dates():
    html, err = load_changelog_html()
    assert not err
    assert format_date("2026-12-01") == "1 December 2026"
    assert "1 December 2026" in html
    assert "3 November 2026" in html
    assert "<b>Feature:</b>" in html
    assert "<b>Fix:</b>" in html
    assert "<b>Features</b>" not in html
    assert "<b>Bug Fixes</b>" not in html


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
    assert re.search(r"Feature:", text)
    assert re.search(r"Fix:", text)
    assert "Bug Fixes" not in text
    assert "skip" in text.lower()
