# -*- coding: utf-8 -*-
"""kroppy fill/edge cleanup must stay pixel-identical to pdf-fill-solid.py."""
import os
import importlib.util

import numpy as np
import pytest

SCRIPT = os.path.expanduser("~/src/desky-scan-tools/pdf-fill-solid.py")


def _load_script():
    if not os.path.isfile(SCRIPT):
        pytest.skip("pdf-fill-solid.py not found at %s" % SCRIPT)
    spec = importlib.util.spec_from_file_location("pdf_fill_solid_ref", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _synthetic(h=80, w=120):
    """A solid black block with a 2x2 hole and a 1-px notch on a straight edge."""
    black = np.zeros((h, w), dtype=bool)
    black[10:70, 15:105] = True
    black[30:32, 50:52] = False          # enclosed 2x2 hole
    black[10, 40:41] = False             # 1-px notch on the top edge
    black[8, 60] = True                  # 1-px bump just outside the top edge
    return black


def _pil_from_black(black):
    from PIL import Image
    white = (~np.asarray(black, dtype=bool)).astype(np.uint8) * 255
    return Image.fromarray(white, mode="L").convert("1")


class _Args(object):
    def __init__(self, **kw):
        self.max_hole = 16
        self.surround = 0.85
        self.density = 0.6
        self.window = 15
        self.no_edges = False
        self.edge_min_run = 12
        self.edge_max_notch = 1
        self.no_bumps = False
        self.edge_passes = 2
        self._st = (0, 0, 0)
        for k, v in kw.items():
            setattr(self, k, v)


@pytest.mark.parametrize("dpi", [600, 300])
def test_fill_and_edges_match_pdf_fill_solid_process(dpi):
    from krop.cleanup import CleanupSettings, apply_cleanup

    mod = _load_script()
    black = _synthetic()
    img = _pil_from_black(black)
    args = _Args()
    script_out, script_in, _changed = mod.process(img, args, float(dpi))
    # process() rebuilds black from the PIL image; use that as the input
    # so a mode-1 conversion cannot hide a convention mismatch.
    opts = CleanupSettings(
        despeckle=False, fill=True, max_hole=16, surround=0.85,
        density=0.6, window=15, edges=True, edge_min_run=12,
        edge_max_notch=1, edge_bumps=True, edge_passes=2,
    )
    got, stats = apply_cleanup(script_in, opts, dpi=dpi)
    assert got.shape == script_out.shape
    assert np.array_equal(got, script_out)
    assert stats["filled"] == args._st[0]
    assert stats["added"] == args._st[1]
    assert stats["removed"] == args._st[2]


def test_cleanup_settings_key_changes_when_options_change():
    from krop.cleanup import CleanupSettings
    a = CleanupSettings()
    b = CleanupSettings(max_hole=32)
    c = CleanupSettings(fill=False, edges=False, despeckle=False)
    assert a.key() != b.key()
    assert c.key() == "off"
    assert a.key() != c.key()
