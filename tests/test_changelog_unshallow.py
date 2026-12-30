"""Shallow clones are unshallowed before the combined changelog is built."""
import os
import subprocess
import sys

import importlib.util

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load():
    spec = importlib.util.spec_from_file_location(
        "kroppy_build_changelog", os.path.join(ROOT, "packaging", "build_changelog.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com"] + list(args),
                   cwd=str(cwd), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def test_unshallow_if_needed(tmp_path):
    unshallow_if_needed = _load().unshallow_if_needed
    src = tmp_path / "src"
    src.mkdir()
    _git(src, "init", "-q")
    for i in range(3):
        (src / "f").write_text(str(i))
        _git(src, "add", "f")
        _git(src, "commit", "-q", "-m", "c%d" % i)
    shallow = tmp_path / "shallow"
    _git(tmp_path, "clone", "-q", "--depth", "1", src.as_uri(), str(shallow))
    count = lambda p: subprocess.run(["git", "rev-list", "--count", "HEAD"], cwd=str(p),
                                     stdout=subprocess.PIPE).stdout.strip()
    assert count(shallow) == b"1"
    assert unshallow_if_needed(str(shallow)) == "unshallowed"
    assert count(shallow) == b"3"
    assert unshallow_if_needed(str(shallow)) == "not shallow"


def test_unshallow_fails_softly(tmp_path):
    unshallow_if_needed = _load().unshallow_if_needed
    src = tmp_path / "src"
    src.mkdir()
    _git(src, "init", "-q")
    (src / "f").write_text("x")
    _git(src, "add", "f")
    _git(src, "commit", "-q", "-m", "c")
    (src / "f").write_text("y")
    _git(src, "commit", "-q", "-am", "d")
    shallow = tmp_path / "shallow"
    _git(tmp_path, "clone", "-q", "--depth", "1", src.as_uri(), str(shallow))
    _git(shallow, "remote", "set-url", "origin", str(tmp_path / "missing"))
    status = unshallow_if_needed(str(shallow))
    assert status.startswith("unshallow failed")
    assert unshallow_if_needed(str(tmp_path / "nowhere")) == "not shallow"
