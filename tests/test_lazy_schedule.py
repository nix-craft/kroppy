# -*- coding: utf-8 -*-
"""Lazy analysis: other pages get only the first pass until Analyze all."""
from krop.scheduler import Scheduler, P3


def test_lazy_runs_first_pass_without_idle_then_stops():
    s = Scheduler(idle_delay=999, workers=4, lazy=True)
    s.configure(4, 0)
    assert s.next_page_to_submit() == (0, "full")
    s.mark_scanned(0, "full")
    s.scanned[1] = "cheap"
    s.scanned[2] = "cheap"
    s.scanned[3] = "cheap"
    # Every other page has its first pass: nothing more until Analyze all.
    assert s.next_page_to_submit() is None
    assert s.tier({"kind": "measure", "page": 2, "xref": 5, "target": "jbig2"}) is None
    s.set_analyze_all(True)
    nxt = s.next_page_to_submit()
    assert nxt is not None and nxt[1] == "full"
    assert s.tier({"kind": "measure", "page": 2, "xref": 5, "target": "jbig2"}) == P3


def test_lazy_first_pass_is_queued_on_open():
    s = Scheduler(idle_delay=999, workers=4, lazy=True)
    s.configure(3, 0)
    s.mark_scanned(0, "full")
    spec = s.next_page_to_submit()
    assert spec is not None and spec[1] == "cheap"
    assert s.tier({"kind": "page", "page": spec[0], "cheap": True}) == P3


def test_configure_resets_analyze_all():
    s = Scheduler(lazy=True)
    s.set_analyze_all(True)
    s.configure(2, 0)
    assert s.analyze_all is False
