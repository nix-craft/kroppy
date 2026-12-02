import os
import pickle

from krop.scheduler import P3, Scheduler
from krop.workpool import _call_analyze_page, close_pool, default_worker_count, run_page_job


def test_default_worker_count_uses_cpu_and_env(monkeypatch):
    monkeypatch.delenv("KROPPY_WORKERS", raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: 4)

    class FakeSettings(object):
        def value(self, _key, default=""):
            return default

    monkeypatch.setattr("krop.qt.QSettings", FakeSettings)
    assert default_worker_count() == 4
    monkeypatch.setenv("KROPPY_WORKERS", "3")
    assert default_worker_count() == 3
    monkeypatch.setenv("KROPPY_WORKERS", "0")
    assert default_worker_count() == 1
    monkeypatch.setenv("KROPPY_WORKERS", "nope")
    assert default_worker_count() == 4


def test_default_worker_count_reads_settings(monkeypatch):
    monkeypatch.delenv("KROPPY_WORKERS", raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: 8)

    class FakeSettings(object):
        def value(self, key, default=""):
            if key == "Analysis/Workers":
                return "2"
            return default

    monkeypatch.setattr("krop.qt.QSettings", FakeSettings)
    assert default_worker_count() == 2


def _queued_pages(sched, pages, cheap=False):
    for index in pages:
        sched.add(("page", index), {"kind": "page", "page": index, "cheap": cheap, "_key": ("page", index)})


def test_scheduler_uses_all_workers_when_focus_is_done():
    sched = Scheduler(idle_delay=0, workers=4)
    sched.configure(8, 0)
    sched.mark_scanned(0, "full")
    now = sched.idle_at + 2
    _queued_pages(sched, range(1, 5))
    got = []
    for i in range(4):
        job = sched.pop(now=now)
        assert job is not None, "expected worker slot %s to get a P3 job" % i
        sched.set_running(job["_tier"], job["page"], token="w%s" % (i + 1))
        got.append(job)
    assert [job["page"] for job in got] == [1, 2, 3, 4]
    assert all(job["_tier"] == P3 for job in got)
    assert sched.pop(now=now) is None
    assert sched.p3_running == 4
    assert sched.running_tier == P3


def test_scheduler_reserves_a_slot_while_focus_needs_work():
    sched = Scheduler(idle_delay=0, workers=4)
    sched.configure(8, 0)
    now = sched.idle_at + 2
    _queued_pages(sched, range(1, 5))
    got = []
    for i in range(4):
        job = sched.pop(now=now)
        if job is None:
            break
        sched.set_running(job["_tier"], job["page"], token="w%s" % (i + 1))
        got.append(job)
    assert len(got) == 3
    assert sched.pop(now=now) is None
    assert sched.p3_running == 3


def test_scheduler_can_claim_several_other_pages():
    sched = Scheduler(idle_delay=0, workers=4)
    sched.configure(8, 0)
    opened = sched.idle_at
    assert sched.claim_next_page("/tmp/doc.pdf", 4.0, 1, opened) == ("page", 0)
    sched.pop(opened)
    sched.mark_scanned(0, "full")
    later = opened + 2
    claimed = []
    for _ in range(6):
        key = sched.claim_next_page("/tmp/doc.pdf", 4.0, 1, later)
        if key is None:
            break
        claimed.append(key[1])
    assert claimed == [1, 2, 3, 4]


def test_analyze_page_helper_is_picklable():
    pickle.dumps(_call_analyze_page)


def test_run_page_job_via_process_pool():
    path = os.path.join(os.path.dirname(__file__), "data", "scanlike.pdf")
    if not os.path.isfile(path):
        return
    job = {"path": path, "page": 0, "threshold": 4.0, "cheap": True}
    try:
        result = run_page_job(job, workers=2)
    finally:
        close_pool()
    assert isinstance(result, dict)
    assert result.get("page") == 1 or result.get("scan")


def test_warm_pool_opens_the_doc_in_each_worker():
    """Warmup imports analysis libraries and opens the PDF in every worker."""
    from krop.workpool import warm_pool, _get_pool, _worker_holds_docs, close_pool

    path = os.path.join(os.path.dirname(__file__), "data", "scanlike.pdf")
    if not os.path.isfile(path):
        return
    try:
        warm_pool(2, path=path)
        pool = _get_pool(2)
        assert pool is not None
        flags = list(pool.map(_worker_holds_docs, [path, path]))
        assert flags == [True, True]
        result = run_page_job({"path": path, "page": 0, "threshold": 4.0, "cheap": True}, workers=2)
        assert isinstance(result, dict)
    finally:
        close_pool()
