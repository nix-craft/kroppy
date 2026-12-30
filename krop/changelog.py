# -*- coding: utf-8 -*-
"""Load and display the kroppy changelog shipped with the app."""
import os
import re
import sys

DATE_RE = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})\s*$")
ITEM_RE = re.compile(
    r"^-\s+\*\*(Feature|Fix|Change):?\*\*:?\s+(.*)$",
    re.IGNORECASE,
)
BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
CODE_RE = re.compile(r"`([^`]+)`")


def changelog_candidates():
    """Paths to try, starting with the file next to the source or install."""
    here = os.path.dirname(os.path.abspath(__file__))
    paths = [
        os.path.join(here, "CHANGELOG.md"),
        os.path.join(os.path.dirname(here), "CHANGELOG.md"),
        os.path.join(sys.prefix, "share", "kroppy", "CHANGELOG.md"),
    ]
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            paths.append(os.path.join(meipass, "CHANGELOG.md"))
        paths.append(os.path.join(os.path.dirname(sys.executable), "CHANGELOG.md"))
    return paths


def find_changelog():
    """Return the first readable changelog path, or None."""
    for path in changelog_candidates():
        if os.path.isfile(path):
            return path
    return None


def read_changelog(path=None):
    path = path or find_changelog()
    if not path:
        raise FileNotFoundError("changelog file not found")
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def parse_changelog(text):
    """Parse dated, tagged entries into a list of days, newest first.

    Each day is ``{"date": "YYYY-MM-DD", "entries": [{"kind", "text"}, ...]}``.
    Kind is ``feature`` or ``fix``. Entries stay in file order.
    """
    days = []
    current = None
    for raw in text.splitlines():
        line = raw.rstrip()
        match = DATE_RE.match(line)
        if match:
            current = {"date": match.group(1), "entries": []}
            days.append(current)
            continue
        match = ITEM_RE.match(line)
        if match and current is not None:
            kind = match.group(1).lower()
            current["entries"].append({"kind": kind, "text": match.group(2).strip()})
            continue
        if line.startswith(" ") and current is not None and current["entries"]:
            current["entries"][-1]["text"] += " " + line.strip()
    return days


def iter_entries(days):
    """Flatten days into a single newest-first list of tagged entries."""
    items = []
    for day in days:
        for entry in day.get("entries") or []:
            item = dict(entry)
            item["date"] = day["date"]
            items.append(item)
    return items


def dates_newest_first(days):
    dates = [day["date"] for day in days]
    return dates == sorted(dates, reverse=True) and len(dates) == len(set(dates))


def format_date(value):
    year, month, day = (int(part) for part in value.split("-"))
    months = (
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    )
    return "%d %s %d" % (day, months[month - 1], year)


def _escape(text):
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _inline_html(text):
    pieces = []
    last = 0
    for match in BOLD_RE.finditer(text):
        pieces.append(_escape(text[last:match.start()]))
        pieces.append("<b>%s</b>" % _escape(match.group(1)))
        last = match.end()
    pieces.append(_escape(text[last:]))
    html = "".join(pieces)
    return CODE_RE.sub(lambda m: "<code>%s</code>" % _escape(m.group(1)), html)


def changelog_to_html(days, title="kroppy Changelog", uncommitted=None):
    """Simple HTML for a QTextBrowser: one newest-first list, Feature/Fix inline."""
    parts = ["<h2>%s</h2>" % _escape(title)]
    uncommitted = uncommitted or []
    if uncommitted:
        parts.append("<h3>Uncommitted changes</h3>")
        parts.append("<ul>")
        for text in uncommitted:
            parts.append("<li>%s</li>" % _inline_html(text))
        parts.append("</ul>")
    for day in days:
        parts.append("<h3>%s</h3>" % _escape(format_date(day["date"])))
        parts.append("<ul>")
        for entry in day.get("entries") or []:
            tag = {"feature": "Feature", "change": "Change"}.get(entry.get("kind"), "Fix")
            parts.append(
                "<li><b>%s:</b> %s</li>" % (tag, _inline_html(entry.get("text") or ""))
            )
        parts.append("</ul>")
    return "\n".join(parts)


def load_changelog_html(path=None):
    """Return (html, error). error is a message when the file is missing or empty."""
    try:
        text = current_changelog_text(path)
    except OSError as err:
        return "", "Could not read the changelog: %s" % err
    days = parse_changelog(text)
    uncommitted = parse_uncommitted(text)
    if not days and not uncommitted:
        return "", "The changelog file has no dated entries."
    return changelog_to_html(days, uncommitted=uncommitted), ""

# ---------------------------------------------------------------------------
# Always-current changelog.
#
# The shipped CHANGELOG.md is written by hand. Commits made after the last
# commit that touched CHANGELOG.md are added automatically, grouped by date,
# and uncommitted changes in a source checkout are described at the top.
# A source checkout computes this live. Packaged builds bundle the combined
# file written at build time by packaging/build_changelog.py.

import subprocess

GENERATED_NAME = "CHANGELOG.generated.md"
NOTES_FILE = "CHANGELOG.local.md"
NOTES_ENV = "KROPPY_CHANGELOG_NOTES"
GIT_TIMEOUT = 3.0
UNCOMMITTED_HEADING = "## Uncommitted changes"
SKIP_CI_RE = re.compile(r"\s*\[(?:skip ci|ci skip|skip actions|actions skip|no ci)\]\s*", re.IGNORECASE)
FIX_RE = re.compile(r"^(fix|fixes|fixed|bugfix|hotfix|repair|correct|restore|prevent|avoid)\b", re.IGNORECASE)
CHANGE_ITEM_RE = re.compile(r"^-\s+\*\*(Feature|Fix|Change):?\*\*:?\s+(.*)$", re.IGNORECASE)


def generated_candidates():
    """Where a build-time combined changelog may be bundled."""
    here = os.path.dirname(os.path.abspath(__file__))
    paths = [
        os.path.join(here, GENERATED_NAME),
        os.path.join(os.path.dirname(here), GENERATED_NAME),
        os.path.join(sys.prefix, "share", "kroppy", GENERATED_NAME),
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        paths.append(os.path.join(meipass, GENERATED_NAME))
        paths.append(os.path.join(meipass, "krop", GENERATED_NAME))
    if getattr(sys, "frozen", False):
        paths.append(os.path.join(os.path.dirname(sys.executable), GENERATED_NAME))
    return paths


def find_generated():
    for path in generated_candidates():
        if os.path.isfile(path):
            return path
    return None


def bundled_text():
    """Combined changelog written into the package at build time, or None."""
    try:
        from krop import _changelog_build
    except Exception:
        return None
    text = getattr(_changelog_build, "TEXT", None)
    return text if isinstance(text, str) and text.strip() else None


def source_root():
    """Repo root when kroppy runs from a git checkout, else None."""
    if getattr(sys, "frozen", False):
        return None
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if os.path.exists(os.path.join(root, ".git")) and os.path.isfile(os.path.join(root, "CHANGELOG.md")):
        return root
    return None


def _git(root, args, timeout=GIT_TIMEOUT):
    """Run git and return stdout, or None on any failure (missing git, timeout)."""
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["LC_ALL"] = "C"
    try:
        proc = subprocess.run(
            ["git", "--no-pager", "-C", root] + list(args),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, env=env, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", "replace")


def clean_subject(subject):
    """Commit subject without [skip ci] and with single spaces."""
    text = SKIP_CI_RE.sub(" ", subject or "")
    return " ".join(text.split()).strip()


def _norm(text):
    text = clean_subject(text).lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def commits_since_changelog(root):
    """Commits after the last one that touched CHANGELOG.md, newest first.

    Returns a list of (date, subject), or None when git could not answer.
    """
    base = _git(root, ["log", "-1", "--format=%H", "--", "CHANGELOG.md"])
    if base is None:
        return None
    base = base.strip()
    if not base:
        return []
    out = _git(root, ["log", "--no-merges", "--format=%cs%x09%s", base + "..HEAD"])
    if out is None:
        return None
    commits = []
    for line in out.splitlines():
        if "\t" not in line:
            continue
        date, subject = line.split("\t", 1)
        subject = clean_subject(subject)
        if subject and re.match(r"^\d{4}-\d{2}-\d{2}$", date):
            commits.append((date, subject))
    return commits


def _count_lines(path):
    try:
        if os.path.getsize(path) > 5 * 1024 * 1024:
            return None
        with open(path, "rb") as fh:
            data = fh.read()
        if b"\0" in data:
            return None
        return data.count(b"\n") + (0 if data.endswith(b"\n") or not data else 1)
    except OSError:
        return None


def uncommitted_changes(root):
    """Describe uncommitted changes, or None when the tree is clean or git failed.

    Returns {"files": [(path, added, removed)], "added": n, "removed": n, "notes": str}.
    """
    status = _git(root, ["status", "--porcelain", "--untracked-files=all"])
    if status is None:
        return None
    changed = [line for line in status.splitlines() if line.strip()]
    if not changed:
        return None
    files = []
    seen = set()
    numstat = _git(root, ["diff", "--numstat", "HEAD"]) or ""
    for line in numstat.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        added, removed, path = parts[0], parts[1], parts[-1]
        files.append((path, None if added == "-" else int(added), None if removed == "-" else int(removed)))
        seen.add(path)
    for line in changed:
        if not line.startswith("??"):
            continue
        path = line[3:].strip().strip('"')
        if path in seen:
            continue
        files.append((path, _count_lines(os.path.join(root, path)), 0))
        seen.add(path)
    # Files staged or changed but missing from numstat (e.g. no HEAD yet).
    for line in changed:
        if line.startswith("??"):
            continue
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        path = path.strip('"')
        if path not in seen:
            files.append((path, None, None))
            seen.add(path)
    notes = os.environ.get(NOTES_ENV, "").strip()
    if not notes:
        notes_path = os.path.join(root, NOTES_FILE)
        if os.path.isfile(notes_path):
            try:
                with open(notes_path, "r", encoding="utf-8") as fh:
                    notes = fh.read().strip()
            except OSError:
                notes = ""
    return {
        "files": files,
        "added": sum(a or 0 for _, a, _ in files),
        "removed": sum(r or 0 for _, _, r in files),
        "notes": notes,
    }


def _kind_for(subject):
    return "Fix" if FIX_RE.match(subject) else "Feature"


def _plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def uncommitted_markdown(info):
    lines = [UNCOMMITTED_HEADING, ""]
    if info.get("notes"):
        for para in info["notes"].splitlines():
            if para.strip():
                lines.append("- **Change:** %s" % para.strip())
    lines.append("- **Change:** %s not yet committed (+%d, −%d)." % (
        _plural(len(info["files"]), "file"), info["added"], info["removed"]))
    for path, added, removed in info["files"]:
        if added is None and removed is None:
            counts = "binary or unknown"
        elif added is None:
            counts = "binary"
        else:
            counts = "+%d, −%d" % (added, removed)
        lines.append("- **Change:** %s (%s)" % (path, counts))
    lines.append("")
    return "\n".join(lines)


def merge_commits(text, commits):
    """Insert commit subjects not already in text, grouped by date, newest first."""
    if not commits:
        return text
    days = parse_changelog(text)
    known = set()
    blob = _norm(text)
    for day in days:
        for entry in day["entries"]:
            known.add(_norm(entry["text"]))
    fresh = []
    for date, subject in commits:
        key = _norm(subject)
        if not key or key in known or (len(key) > 20 and key in blob):
            continue
        known.add(key)
        fresh.append((date, subject))
    if not fresh:
        return text
    by_date = {}
    for date, subject in fresh:
        by_date.setdefault(date, []).append(subject)

    lines = text.splitlines()
    # Locate each date heading line.
    heads = {}
    for i, line in enumerate(lines):
        m = DATE_RE.match(line.rstrip())
        if m and m.group(1) not in heads:
            heads[m.group(1)] = i
    inserts = []  # (index, new_lines) inserted before index
    prepend = []
    existing_dates = sorted(heads, reverse=True)
    for date in sorted(by_date, reverse=True):
        items = ["- **%s:** %s" % (_kind_for(s), s) for s in by_date[date]]
        if date in heads:
            inserts.append((heads[date] + 1, [""] + items))
        elif existing_dates and date < existing_dates[0] and any(d < date for d in existing_dates):
            older = [d for d in existing_dates if d < date]
            inserts.append((heads[older[0]], ["## %s" % date, ""] + items + [""]))
        elif existing_dates and date < existing_dates[-1]:
            inserts.append((len(lines), ["", "## %s" % date, ""] + items))
        else:
            prepend.append((date, items))
    for index, new_lines in sorted(inserts, key=lambda x: x[0], reverse=True):
        lines[index:index] = new_lines
    if prepend:
        # Before the first date heading, after the intro.
        first = None
        for i, line in enumerate(lines):
            if DATE_RE.match(line.rstrip()):
                first = i
                break
        if first is None:
            first = len(lines)
        block = []
        for date, items in sorted(prepend, key=lambda x: x[0], reverse=True):
            block += ["## %s" % date, ""] + items + [""]
        lines[first:first] = block
    return "\n".join(lines).rstrip("\n") + "\n"


def combined_changelog(root=None, path=None, include_uncommitted=True):
    """CHANGELOG.md plus automatic entries. root enables the live git lookup."""
    if path is None:
        path = os.path.join(root, "CHANGELOG.md") if root else find_changelog()
    text = read_changelog(path)
    if root:
        commits = commits_since_changelog(root)
        # An edited but uncommitted CHANGELOG.md is taken as covering the
        # commits made so far, so its new entries are not repeated.
        if commits and (_git(root, ["status", "--porcelain", "--", "CHANGELOG.md"]) or "").strip():
            commits = []
        if commits:
            text = merge_commits(text, commits)
        if include_uncommitted:
            info = uncommitted_changes(root)
            if info:
                text = uncommitted_markdown(info) + "\n" + text
    return text


def current_changelog_text(path=None):
    """The changelog to show: live in a checkout, else the bundled build, else the file."""
    if path is None:
        root = source_root()
        if root:
            try:
                return combined_changelog(root)
            except OSError:
                pass
        text = bundled_text()
        if text:
            return text
        generated = find_generated()
        if generated:
            path = generated
    return read_changelog(path)


def parse_uncommitted(text):
    """Entries of the leading Uncommitted changes section, if any."""
    entries = []
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        if line.strip() == UNCOMMITTED_HEADING:
            start = i + 1
        break
    if start is None:
        return entries
    for raw in lines[start:]:
        line = raw.rstrip()
        if line.startswith("## "):
            break
        m = CHANGE_ITEM_RE.match(line)
        if m:
            entries.append(m.group(2).strip())
        elif line.startswith(" ") and entries:
            entries[-1] += " " + line.strip()
    return entries
