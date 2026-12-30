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
    # The newest day moves as entries are added; the older wording stays in the file.
    assert days[0]["date"] >= "2026-12-03"
    blob_all = " ".join(item["text"] for item in entries).lower()
    assert "skip" in blob_all and "re-detect" in blob_all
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


# --- Always-current changelog -------------------------------------------

import subprocess

from krop import changelog as cl


def _git(root, *args, date=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    if date:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date + "T12:00:00"
    subprocess.run(["git", "-C", str(root)] + list(args), check=True, env=env,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _commit(root, name, message, date):
    (root / name).write_text(message + "\n", encoding="utf-8")
    _git(root, "add", name)
    _git(root, "commit", "-m", message, date=date)


BASE = """# Changelog

Intro.

## 2026-12-03

- **Fix:** The Log panel scrolls to the end.

## 2026-12-01

- **Feature:** Lazy analysis.
"""


def _repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "CHANGELOG.md").write_text(BASE, encoding="utf-8")
    _git(root, "add", "CHANGELOG.md")
    _git(root, "commit", "-m", "Write changelog [skip ci]", date="2026-12-03")
    return root


def test_clean_subject_strips_skip_ci():
    assert cl.clean_subject("Add thing [skip ci]") == "Add thing"
    assert cl.clean_subject("[ci skip] Add  thing") == "Add thing"


def test_commits_after_changelog_are_added_by_date(tmp_path):
    root = _repo(tmp_path)
    _commit(root, "a.py", "Add a new button [skip ci]", "2026-12-10")
    _commit(root, "b.py", "Fix a crash on open [skip ci]", "2026-12-11")
    _commit(root, "c.py", "Speed up saving", "2026-12-11")
    text = cl.combined_changelog(str(root))
    days = cl.parse_changelog(text)
    assert [d["date"] for d in days] == ["2026-12-11", "2026-12-10", "2026-12-03", "2026-12-01"]
    assert cl.dates_newest_first(days)
    assert [e["text"] for e in days[0]["entries"]] == ["Speed up saving", "Fix a crash on open"]
    assert days[0]["entries"][1]["kind"] == "fix"
    assert days[1]["entries"][0]["text"] == "Add a new button"
    assert "skip ci" not in text.lower()
    assert "Write changelog" not in text
    assert "Uncommitted changes" not in text


def test_no_duplicates_when_changelog_already_lists_commit(tmp_path):
    root = _repo(tmp_path)
    _commit(root, "a.py", "Add a new button", "2026-12-10")
    # Hand-written entry with the same wording, committed without CHANGELOG... 
    path = root / "CHANGELOG.md"
    path.write_text(BASE.replace("## 2026-12-03\n", "## 2026-12-10\n\n- **Feature:** Add a new button.\n\n## 2026-12-03\n"), encoding="utf-8")
    text = cl.combined_changelog(str(root))
    assert text.count("Add a new button") == 1
    # Once CHANGELOG.md is committed, earlier commits are covered.
    _git(root, "commit", "-am", "Update changelog", date="2026-12-10")
    text = cl.combined_changelog(str(root))
    assert text.count("Add a new button") == 1


def test_uncommitted_changes_section(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    monkeypatch.delenv(cl.NOTES_ENV, raising=False)
    (root / "a.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
    (root / "new.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
    _git(root, "add", "a.py")
    _git(root, "commit", "-m", "Add a", date="2026-12-10")
    (root / "a.py").write_text("x = 1\ny = 3\nz = 4\n", encoding="utf-8")
    text = cl.combined_changelog(str(root))
    assert text.startswith(cl.UNCOMMITTED_HEADING)
    entries = cl.parse_uncommitted(text)
    assert entries[0].startswith("2 files not yet committed (+5, −1)")
    assert "a.py (+2, −1)" in entries
    assert "new.txt (+3, −0)" in entries
    html = cl.changelog_to_html(cl.parse_changelog(text), uncommitted=entries)
    assert html.index("Uncommitted changes") < html.index("10 December 2026")
    # A description from the environment or a local notes file comes first.
    (root / cl.NOTES_FILE).write_text("Trying a new save path\n", encoding="utf-8")
    assert cl.parse_uncommitted(cl.combined_changelog(str(root)))[0] == "Trying a new save path"
    monkeypatch.setenv(cl.NOTES_ENV, "Notes from env")
    assert cl.parse_uncommitted(cl.combined_changelog(str(root)))[0] == "Notes from env"
    # Build output can leave the section out.
    assert "Uncommitted" not in cl.combined_changelog(str(root), include_uncommitted=False)


def test_falls_back_when_git_is_missing(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    _commit(root, "a.py", "Add a new button", "2026-12-10")
    monkeypatch.setattr(cl, "_git", lambda *a, **k: None)
    assert cl.combined_changelog(str(root)) == BASE


def test_bundled_generated_changelog_used_outside_checkout(tmp_path, monkeypatch):
    gen = tmp_path / cl.GENERATED_NAME
    gen.write_text(BASE.replace("Lazy analysis.", "Bundled build entry."), encoding="utf-8")
    monkeypatch.setattr(cl, "source_root", lambda: None)
    monkeypatch.setattr(cl, "find_generated", lambda: str(gen))
    monkeypatch.setattr(cl, "bundled_text", lambda: None)
    assert "Bundled build entry." in cl.current_changelog_text()
    monkeypatch.setattr(cl, "find_generated", lambda: None)
    assert "Bundled build entry." not in cl.current_changelog_text()


def test_build_script_writes_combined_changelog(tmp_path):
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = tmp_path / "out.md"
    subprocess.run([sys.executable, os.path.join(root, "packaging", "build_changelog.py"),
                    "-o", str(out)], check=True, cwd=root)
    days = cl.parse_changelog(out.read_text(encoding="utf-8"))
    assert days and cl.dates_newest_first(days)


def test_bundled_module_used_outside_checkout(monkeypatch):
    monkeypatch.setattr(cl, "source_root", lambda: None)
    monkeypatch.setattr(cl, "bundled_text", lambda: BASE.replace("Lazy analysis.", "Bundled module entry."))
    assert "Bundled module entry." in cl.current_changelog_text()
