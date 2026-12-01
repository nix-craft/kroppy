"""`krop --go` must crop and exit on its own (no window shown)."""
import subprocess, sys
import pymupdf

from tests.conftest import cli_env


def _margined_pdf(path, pages=4):
    """A letter-size PDF whose ink sits well inside the page.

    tests/data/scanlike.pdf has ink out to the page edges, so --trim
    cannot shrink the MediaBox enough for a meaningful crop check.
    """
    pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 612, 792), False)
    pix.clear_with(255)
    pix.set_rect(pymupdf.IRect(120, 140, 480, 640), (0,))
    png = pix.tobytes("png")
    doc = pymupdf.open()
    for _ in range(pages):
        page = doc.new_page(width=612, height=792)
        page.insert_image(page.rect, stream=png)
    doc.save(path)
    doc.close()


def test_go_exits_and_crops(tmp_path):
    src = str(tmp_path / "scan.pdf")
    out = str(tmp_path / "go.pdf")
    _margined_pdf(src)
    env = cli_env(tmp_path)
    subprocess.run([sys.executable, "-m", "krop", "--go", "--trim", "--trim-use", "all",
                    "--optimize", "no", "--log", "off", "-o", out, src],
                   env=env, timeout=120, check=True)
    doc = pymupdf.open(out)
    assert doc.page_count == 4
    assert all(p.mediabox.width < 612 * 0.8 for p in doc)
