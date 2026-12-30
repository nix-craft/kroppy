"""Read-only memory reporting on the control socket."""
import os
import subprocess
import sys

import pytest

from krop import meminspect


class Node(object):
    def __init__(self):
        self.child = None
        self.data = None

    @property
    def boom(self):
        raise AssertionError("property evaluated")


def test_memory_report_has_process_and_caches():
    import krop.pdfimage  # noqa: F401
    import krop.imagetarget  # noqa: F401
    rep = meminspect.memory_report(None)
    assert rep["process"]["rss"] > 0
    assert rep["process"]["peak_rss"] >= rep["process"]["rss"]
    names = {c["name"]: c for c in rep["caches"]}
    for n in ("pdfimage._CACHE", "pdfimage._APPLIED", "pdfimage._SAVE", "pdfimage._LIVE",
              "imagetarget._PIXELS", "imagetarget._STREAMS"):
        assert n in names
    assert names["pdfimage._CACHE"]["budget"] == krop.pdfimage.CACHE_BUDGET
    assert names["imagetarget._PIXELS"]["budget"] == krop.imagetarget.PIXELS_BUDGET


def test_memory_reports_child_process():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    try:
        rep = meminspect.memory_report(None)
        pids = [c["pid"] for c in rep["children"]]
        assert proc.pid in pids
        assert rep["children_rss"] > 0
    finally:
        proc.kill()
        proc.wait()


def test_cache_bytes_counted():
    import krop.pdfimage as pi
    key = ("/nonexistent/sk26.pdf", 1, "keep")
    with pi._CACHE_LOCK:
        pi._CACHE[key] = {"encoded": {"data": b"x" * 10000}, "nbytes": 10000}
    try:
        names = {c["name"]: c for c in meminspect.known_caches(None)}
        assert names["pdfimage._CACHE"]["entries"] >= 1
        assert names["pdfimage._CACHE"]["bytes"] >= 10000
    finally:
        with pi._CACHE_LOCK:
            pi._CACHE.pop(key, None)


def test_inspect_roots_and_cache_path():
    import krop.pdfimage as pi
    top = meminspect.inspect(None)
    assert {i["name"] for i in top["items"]} == {"window", "caches"}
    rep = meminspect.inspect(None, "caches.pdfimage._CACHE")
    assert rep["type"] == "OrderedDict"
    rep2 = meminspect.inspect(None, 'caches["pdfimage._CACHE"]')
    assert rep2["type"] == "OrderedDict"


def test_inspect_sorts_largest_first_and_limits():
    class W(object):
        pass
    w = W()
    w.small = b"a"
    w.big = b"b" * 100000
    w.mid = [b"c" * 1000]
    rep = meminspect.inspect(w, "window", limit=2)
    assert [i["name"] for i in rep["items"]] == ["big", "mid"]
    assert rep["items"][0]["size"] >= 100000
    assert rep["children"] == 3 and rep["shown"] == 2


def test_inspect_navigates_keys_and_cycles():
    class W(object):
        pass
    w = W()
    a = Node()
    a.child = a  # cycle
    w.store = {("/x.pdf", 3, "jbig2"): a, "list": [1, b"zz"]}
    rep = meminspect.inspect(w, 'window.store[("/x.pdf", 3, "jbig2")]')
    assert rep["type"] == "Node"
    assert rep["items"][0]["name"] in ("child", "data")
    rep = meminspect.inspect(w, "window.store.list[1]")
    assert rep["type"] == "bytes" and rep["size"] >= 2
    with pytest.raises(KeyError):
        meminspect.inspect(w, "window.nope")


def test_inspect_does_not_evaluate_properties():
    class W(object):
        boom = property(lambda self: (_ for _ in ()).throw(AssertionError("property")))
    w = W()
    w.x = 1
    rep = meminspect.inspect(w, "window")
    assert [i["name"] for i in rep["items"]] == ["x"]


def test_shared_numpy_buffers_counted_once():
    np = pytest.importorskip("numpy")
    base = np.zeros(100000, dtype=np.uint8)
    holder = {"a": base, "b": base[10:], "c": base.reshape(100, 1000), "d": base}
    sizer = meminspect._Sizer(deadline=1e18)
    size = sizer.size(holder, 0)
    assert 100000 <= size < 110000


def test_qimage_counted_once_and_by_pixels():
    pytest.importorskip("krop.qt")
    from krop.qt import QImage
    img = QImage(100, 50, QImage.Format.Format_RGB32 if hasattr(QImage, "Format") else QImage.Format_RGB32)
    sizer = meminspect._Sizer(deadline=1e18)
    size = sizer.size([img, img], 0)
    assert 100 * 50 * 4 <= size < 100 * 50 * 4 + 5000


def test_inspect_time_bound():
    class W(object):
        pass
    w = W()
    w.many = [b"x" * 10 for _ in range(5000)]
    rep = meminspect.inspect(w, "window", time_limit=0.1)
    assert rep["elapsed_ms"] < 5000


def test_control_memory_inspect_help(window, qapp, short_runtime):
    import threading
    from krop.control import start_control
    from krop.ctl import transact, build_args
    from tests.conftest import control_sock
    from tests.test_control import _call

    sock = control_sock(short_runtime)
    server = start_control(window, sock)
    assert server is not None
    mem = _call(qapp, sock, "memory")
    assert mem["process"]["rss"] > 0
    assert any(c["name"] == "pdfimage._CACHE" for c in mem["caches"])
    top = _call(qapp, sock, "inspect")
    assert {i["name"] for i in top["items"]} == {"window", "caches"}
    win = _call(qapp, sock, "inspect", {"path": "window", "limit": 5})
    assert win["type"] == "MainWindow" and len(win["items"]) <= 5
    viewer = _call(qapp, sock, "inspect", {"path": "window._viewer"})
    assert viewer["children"] > 0
    cmds = {c["cmd"] for c in _call(qapp, sock, "help")["commands"]}
    assert {"memory", "inspect", "help", "state"} <= cmds
    assert build_args("inspect", ["window", "5"]) == {"path": "window", "limit": 5}
    assert build_args("memory", []) == {}


def test_inspect_excludes_and_lists_back_references():
    class W(object):
        pass

    w = W()
    viewer = Node()
    selections = Node()
    helper = Node()
    w.viewer_data = viewer
    w.big = b"x" * 200000
    w.helper = helper
    viewer.back = w                 # ancestor, independent of the attribute name
    viewer.child = selections
    selections.back = viewer        # nested ancestor
    selections.data = b"y" * 1000
    helper.owner = Node()           # owner that was not on the inspected path
    helper.owner.data = b"z" * 300000

    rep = meminspect.inspect(w, "window", limit=50)
    items = {i["name"]: i for i in rep["items"]}
    assert items["viewer_data"]["size"] < 10000
    assert items["helper"]["size"] < 10000
    assert 200000 <= rep["size"] < 220000
    refs = {r["path"] for r in rep["back_references"]}
    assert {"viewer_data.back", "viewer_data.child.back", "helper.owner"} <= refs

    rep = meminspect.inspect(w, "window.viewer_data")
    items = {i["name"]: i for i in rep["items"]}
    assert items["back"]["back_reference"] is True
    assert items["back"]["size"] == 0
    assert items["child"]["size"] >= 1000
    assert items["child"]["back_references"][0]["path"] == "child.back"

    # Even when the display limit hides small rows, back-references remain listed.
    rep = meminspect.inspect(w, "window.viewer_data", limit=1)
    assert rep["truncated"] is True
    assert any(r["path"] == "child.back" for r in rep["back_references"])


def test_inspect_counts_shared_data_without_marking_it_as_back_reference():
    class W(object):
        pass

    w = W()
    shared = [b"s" * 5000]
    w.first = [shared]
    w.both = [shared, shared]
    rep = meminspect.inspect(w, "window")
    items = {i["name"]: i for i in rep["items"]}
    assert 5000 <= items["both"]["size"] < 6000
    assert rep["back_references"] == []
    assert 5000 <= rep["size"] < 9000


def test_inspect_truncated_reflects_display_limit_and_cycles():
    class W(object):
        pass

    w = W()
    w.data = list(range(5))
    w.loop = []
    w.loop.append(w.loop)
    assert meminspect.inspect(w, "window.data", limit=3)["truncated"] is True
    assert meminspect.inspect(w, "window.data", limit=5)["truncated"] is False
    assert meminspect.inspect(w, "window.data", limit=10)["truncated"] is False
    rep = meminspect.inspect(w, "window.loop")
    assert rep["items"][0]["back_reference"] is True
    assert rep["items"][0]["size"] == 0
    assert rep["truncated"] is False


def test_inspect_main_window_is_counted_only_from_the_window(window, qapp):
    class Holder(object):
        pass

    holder = Holder()
    holder.unnamed = window
    window._inspect_test_holder = holder
    try:
        top = meminspect.inspect(window, "", limit=50)
        assert {i["name"]: i for i in top["items"]}["window"]["size"] > 0
        rep = meminspect.inspect(window, "caches")
        assert rep["type"] == "dict"
        rep = meminspect.inspect(window, "window", limit=200)
        row = {i["name"]: i for i in rep["items"]}["_inspect_test_holder"]
        assert row["size"] < 5000
        assert row["back_references"] == [{
            "path": "_inspect_test_holder.unnamed", "type": "MainWindow",
            "back_reference": True}]
    finally:
        del window._inspect_test_holder
