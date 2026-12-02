# -*- coding: utf-8 -*-
"""Save encodes run in parallel, report progress, and keep task order."""
import threading
import time


def test_encode_parallel_runs_concurrently_and_keeps_order(monkeypatch):
    from krop import imagetarget, pdfimage
    active = {"now": 0, "peak": 0}
    lock = threading.Lock()

    def fake_encode(path, xref, target, stored, filt):
        with lock:
            active["now"] += 1
            active["peak"] = max(active["peak"], active["now"])
        time.sleep(0.15)
        with lock:
            active["now"] -= 1
        if xref == 3:
            raise ValueError("boom")
        return {"xref": xref, "target": target}

    monkeypatch.setattr(imagetarget, "encode_file_image", fake_encode)
    tasks = [({"page": i + 1, "xref": i, "bytes": 10, "filter": "DCT"}, "jbig2", "p%d" % i)
             for i in range(6)]
    calls = []
    lines = []
    res = pdfimage._encode_parallel(
        "out.pdf", tasks, 3, progress=lambda label, d, t: calls.append((label, d, t)),
        log=lambda kind, line: lines.append(line))
    items = res["items"]
    assert [it.get("entry", {}).get("xref") for it in items if "entry" in it] == [0, 1, 2, 4, 5]
    assert isinstance(items[3]["error"], ValueError)
    assert active["peak"] >= 2
    assert res["wall"] < 6 * 0.15
    done = [c for c in calls if c[0]]
    assert done[-1][1] == 6 and done[-1][2] == 6
    assert any("of 6 (jbig2)" in c[0] for c in done)
    assert sum(1 for line in lines if line.startswith("encode start")) == 6
    assert all(it.get("worker") for it in items)


def test_encode_parallel_empty():
    from krop import pdfimage
    assert pdfimage._encode_parallel("x.pdf", [], 4)["items"] == []
