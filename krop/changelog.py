# -*- coding: utf-8 -*-
"""Load and display the kroppy changelog shipped with the app."""
import os
import re
import sys

DATE_RE = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})\s*$")
SECTION_RE = re.compile(r"^###\s+(Features|Bug Fixes)\s*$")
ITEM_RE = re.compile(r"^-\s+(.*)$")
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
    """Parse the dated Features / Bug Fixes file into a list of days.

    Each day is ``{"date": "YYYY-MM-DD", "features": [...], "fixes": [...]}``.
    """
    days = []
    current = None
    section = None
    for raw in text.splitlines():
        line = raw.rstrip()
        match = DATE_RE.match(line)
        if match:
            current = {"date": match.group(1), "features": [], "fixes": []}
            days.append(current)
            section = None
            continue
        match = SECTION_RE.match(line)
        if match and current is not None:
            section = "features" if match.group(1) == "Features" else "fixes"
            continue
        match = ITEM_RE.match(line)
        if match and current is not None and section:
            current[section].append(match.group(1).strip())
            continue
        if line.startswith(" ") and current is not None and section and current[section]:
            current[section][-1] += " " + line.strip()
    return days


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


def changelog_to_html(days, title="kroppy Changelog"):
    """Simple HTML for a QTextBrowser, newest date first."""
    parts = ["<h2>%s</h2>" % _escape(title)]
    for day in days:
        parts.append("<h3>%s</h3>" % _escape(format_date(day["date"])))
        for heading, key in (("Features", "features"), ("Bug Fixes", "fixes")):
            items = day.get(key) or []
            if not items:
                continue
            parts.append("<p><b>%s</b></p>" % heading)
            parts.append("<ul>")
            for item in items:
                parts.append("<li>%s</li>" % _inline_html(item))
            parts.append("</ul>")
    return "\n".join(parts)


def load_changelog_html(path=None):
    """Return (html, error). error is a message when the file is missing or empty."""
    try:
        text = read_changelog(path)
    except OSError as err:
        return "", "Could not read the changelog: %s" % err
    days = parse_changelog(text)
    if not days:
        return "", "The changelog file has no dated entries."
    return changelog_to_html(days), ""
