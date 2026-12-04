import pymupdf
import pytest

from folio.engine import open_document
from folio.engine.ocr import (
    OcrUnavailable, available_languages, language_name, recognize, tessdata_for,
)

LINES = [("Invoice number 12345 total due", 18, 100), ("Payment received with thanks", 14, 160)]


def make_scan(path, rotations=(0,)):
    """A PDF of page images (no text), one page per rotation, each upright on screen."""
    src = pymupdf.open()
    page = src.new_page(width=612, height=792)
    for text, size, y in LINES:
        page.insert_text((72, y), text, fontsize=size)
    pix = page.get_pixmap(dpi=200)
    out = pymupdf.open()
    for rot in rotations:
        w, h = (612, 792) if rot in (0, 180) else (792, 612)
        p = out.new_page(width=w, height=h)
        p.set_rotation(rot)
        p.insert_image(p.cropbox, pixmap=pix, rotate=rot)
    out.save(path)
    return str(path)


def test_english_is_bundled():
    langs = available_languages()
    assert "eng" in langs
    assert tessdata_for("eng")
    assert language_name("eng+deu") == "English+German"


def test_missing_language_explains_how_to_get_it():
    with pytest.raises(OcrUnavailable, match="traineddata"):
        tessdata_for("klingon")


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_scanned_page_becomes_searchable_in_the_right_place(tmp_path, rotation):
    doc = open_document(make_scan(tmp_path / "scan.pdf", [rotation]))
    assert not doc.has_text(0)
    assert doc.search(0, "Invoice") == []
    result = recognize(doc.ocr_source(), [0])
    assert result.words[0] >= 8
    assert doc.apply_ocr(result) == 1
    assert doc.has_text(0)
    hit = doc.search(0, "Invoice")[0]
    # Lands where the word is drawn on screen (the source had it at x=72, y≈82-105).
    assert abs(hit.x0 - 72) < 6 and 75 < hit.y0 < 100 and hit.width > hit.height
    assert doc.search(0, "12345") and doc.search(0, "received")


def test_overlay_does_not_duplicate_the_scan(tmp_path):
    path = make_scan(tmp_path / "scan.pdf")
    before = len(open(path, "rb").read())
    doc = open_document(path)
    result = recognize(doc.ocr_source(), [0])
    assert len(result.pages[0]) < 30_000
    doc.apply_ocr(result)
    out = tmp_path / "out.pdf"
    doc.save(str(out))
    assert out.stat().st_size < before + 40_000
    with pymupdf.open(out) as d:
        assert len(d[0].get_images(full=True)) == 1


def test_progress_cancel_and_undo(tmp_path):
    doc = open_document(make_scan(tmp_path / "scan.pdf", [0, 0, 0]))
    seen = []
    result = recognize(doc.ocr_source(), [0, 1, 2],
                       progress=lambda done, total: seen.append((done, total)),
                       cancelled=lambda: len(seen) >= 2)
    assert result.cancelled and sorted(result.pages) == [0, 1]
    assert seen == [(1, 3), (2, 3)]
    snap = doc.snapshot()
    doc.apply_ocr(result)
    assert doc.has_text(1) and not doc.has_text(2)
    doc.restore(snap)
    assert not doc.has_text(0)


def test_blank_page_yields_nothing(tmp_path):
    d = pymupdf.open()
    d.new_page()
    p = str(tmp_path / "blank.pdf")
    d.save(p)
    doc = open_document(p)
    result = recognize(doc.ocr_source(), [0])
    assert result.pages == {} and doc.apply_ocr(result) == 0


def test_languages_from_different_folders_are_combined(tmp_path, monkeypatch):
    from folio.engine.ocr import BUNDLED_TESSDATA
    extra = tmp_path / "extra"
    extra.mkdir()
    # A stand-in second language (a copy of English under another code).
    (extra / "zzz.traineddata").write_bytes((BUNDLED_TESSDATA / "eng.traineddata").read_bytes())
    monkeypatch.setenv("FOLIO_TESSDATA", str(extra))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "data"))
    assert {"eng", "zzz"} <= set(available_languages())
    folder = tessdata_for("eng+zzz")
    assert folder.startswith(str(tmp_path / "data"))
    doc = open_document(make_scan(tmp_path / "scan.pdf"))
    assert recognize(doc.ocr_source(), [0], language="eng+zzz").words[0] >= 8
