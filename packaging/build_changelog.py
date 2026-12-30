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
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from krop import changelog  # noqa: E402


UNSHALLOW_TIMEOUT = 120


def unshallow_if_needed(root, timeout=UNSHALLOW_TIMEOUT):
    """Fetch the full history when root is a shallow clone (CI uses depth 1).

    Returns a short status string. Any failure (no network, timeout, no git)
    is reported but never stops the build.
    """
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        proc = subprocess.run(
            ["git", "-C", root, "rev-parse", "--is-shallow-repository"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10,
            env=env, stdin=subprocess.DEVNULL)
        if proc.returncode != 0 or proc.stdout.decode("utf-8", "replace").strip() != "true":
            return "not shallow"
        proc = subprocess.run(
            ["git", "-C", root, "fetch", "--unshallow", "--quiet"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
            env=env, stdin=subprocess.DEVNULL)
        if proc.returncode != 0:
            return "unshallow failed: %s" % proc.stderr.decode("utf-8", "replace").strip()[:200]
        return "unshallowed"
    except subprocess.TimeoutExpired:
        return "unshallow timed out"
    except (OSError, subprocess.SubprocessError) as err:
        return "unshallow failed: %s" % err


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-o", "--output", default=os.path.join(ROOT, "krop", changelog.GENERATED_NAME))
    parser.add_argument("--module", action="store_true",
                        help="also write krop/_changelog_build.py, which PyInstaller bundles with the krop package")
    parser.add_argument("--no-uncommitted", action="store_true",
                        help="leave out the Uncommitted changes section")
    args = parser.parse_args(argv)
    root = ROOT if os.path.exists(os.path.join(ROOT, ".git")) else None
    if root:
        status = unshallow_if_needed(root)
        if status != "not shallow":
            print("changelog: %s" % status)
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
