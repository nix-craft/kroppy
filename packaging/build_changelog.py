#! /usr/bin/env python3
"""Write the combined changelog that packaged builds bundle.

Combines CHANGELOG.md with any commits made after it was last updated and,
unless --no-uncommitted is given, a description of uncommitted changes.
Run from anywhere before packaging (PyInstaller, pip/setup.py, AppImage).
Output defaults to krop/CHANGELOG.generated.md, which krop.changelog reads
when it is not running from a git checkout.
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from krop import changelog  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-o", "--output", default=os.path.join(ROOT, "krop", changelog.GENERATED_NAME))
    parser.add_argument("--module", action="store_true",
                        help="also write krop/_changelog_build.py, which PyInstaller bundles with the krop package")
    parser.add_argument("--no-uncommitted", action="store_true",
                        help="leave out the Uncommitted changes section")
    args = parser.parse_args(argv)
    root = ROOT if os.path.exists(os.path.join(ROOT, ".git")) else None
    text = changelog.combined_changelog(
        root=root, path=os.path.join(ROOT, "CHANGELOG.md"),
        include_uncommitted=not args.no_uncommitted)
    with open(args.output, "w", encoding="utf-8") as fh:
        fh.write(text)
    if args.module:
        module = os.path.join(ROOT, "krop", "_changelog_build.py")
        with open(module, "w", encoding="utf-8") as fh:
            fh.write("# Generated at build time by packaging/build_changelog.py. Do not edit.\n")
            fh.write("TEXT = %r\n" % (text,))
        print("wrote %s" % module)
    print("wrote %s%s" % (args.output, "" if root else " (no git history; CHANGELOG.md only)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
