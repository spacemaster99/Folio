"""Tests for replace, combine, page numbers, watermarks, links and protection."""

import math

import pymupdf
import pytest

from folio.engine import (
    PasswordRequired, Position, combine_files, new_document, open_document,
)
from folio.engine.mupdf_backend import MuPDFDocument


def heading_numbers(doc):
    out = []
    for i in range(doc.page_count):
        text = " ".join(w.text for w in doc.words(i))
        out.append(text.split("heading")[0].strip() if "heading" in text else text)
    return out


def make_pdf(path, labels, password=None):
    d = pymupdf.open()
    for label in labels:
        d.new_page().insert_text((72, 100), f"{label} heading", fontsize=20)
    kw = {}
    if password:
        kw = dict(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw=password, user_pw=password)
    d.save(path, **kw)
    return str(path)


# ---- replace / combine -------------------------------------------------------

def test_replace_pages_middle(tmp_path):
    a = make_pdf(tmp_path / "a.pdf", ["A1", "A2", "A3", "A4"])
    b = make_pdf(tmp_path / "b.pdf", ["B1", "B2", "B3"])
    doc = open_document(a)
    assert doc.replace_pages(1, 2, b) == 3
    assert heading_numbers(doc) == ["A1", "B1", "B2", "B3", "A4"]


def test_replace_pages_with_source_range_and_whole_doc(tmp_path):
    a = make_pdf(tmp_path / "a.pdf", ["A1", "A2"])
    b = make_pdf(tmp_path / "b.pdf", ["B1", "B2", "B3"])
    doc = open_document(a)
    assert doc.replace_pages(0, 1, b, src_first=2, src_last=2) == 1
    assert heading_numbers(doc) == ["B3"]


def test_replace_pages_bad_ranges(tmp_path):
    a = make_pdf(tmp_path / "a.pdf", ["A1", "A2"])
    b = make_pdf(tmp_path / "b.pdf", ["B1"])
    doc = open_document(a)
    with pytest.raises(IndexError):
        doc.replace_pages(1, 5, b)
    with pytest.raises(IndexError):
        doc.replace_pages(0, 0, b, src_first=0, src_last=3)
    assert heading_numbers(doc) == ["A1", "A2"]


def test_insert_and_replace_from_password_protected_file(tmp_path):
    a = make_pdf(tmp_path / "a.pdf", ["A1", "A2"])
    b = make_pdf(tmp_path / "b.pdf", ["B1"], password="pw")
    doc = open_document(a)
    with pytest.raises(PasswordRequired):
        doc.replace_pages(0, 0, b)
    doc.replace_pages(0, 0, b, password="pw")
    doc.insert_pdf(b, password="pw")
    assert heading_numbers(doc) == ["B1", "A2", "B1"]


def test_combine_files(tmp_path):
    a = make_pdf(tmp_path / "a.pdf", ["A1", "A2"])
    b = make_pdf(tmp_path / "b.pdf", ["B1"], password="pw")
    c = make_pdf(tmp_path / "c.pdf", ["C1"])
    doc = combine_files([c, a, b], {b: "pw"})
    assert heading_numbers(doc) == ["C1", "A1", "A2", "B1"]
    assert doc.path is None and doc.modified
    with pytest.raises(PasswordRequired):
        combine_files([a, b])
    with pytest.raises(ValueError):
        combine_files([])


def test_links_survive_combine_and_replace(tmp_path):
    src = pymupdf.open()
    for _ in range(2):
        src.new_page()
    src[0].insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 72, 200, 90),
                        "uri": "https://example.org"})
    src[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(72, 100, 200, 120),
                        "page": 1})
    p = str(tmp_path / "links.pdf")
    src.save(p)
    doc = combine_files([p])
    links = doc.links(0)
    assert {l.uri for l in links if l.uri} == {"https://example.org"}
    assert [l.page for l in links if l.page >= 0] == [1]


# ---- page numbers & watermark ---------------------------------------------------

def stamped_lines(doc, i):
    """(text, display bbox, display direction) of each text line on a page."""
    page = doc._doc[i]
    m = page.rotation_matrix
    rot_only = pymupdf.Matrix(m.a, m.b, m.c, m.d, 0, 0)
    out = []
    for b in page.get_text("dict")["blocks"]:
        for line in b.get("lines", []):
            text = "".join(s["text"] for s in line["spans"])
            bbox = pymupdf.Rect(line["bbox"]) * m
            bbox.normalize()
            d = pymupdf.Point(line["dir"]) * rot_only
            out.append((text, bbox, (round(d.x, 2), round(d.y, 2))))
    return out


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("position", list(Position))
def test_page_numbers_upright_in_the_right_corner(rotation, position):
    doc = new_document()
    doc.rotate_pages([0], rotation)
    doc.add_page_numbers([0], "Page {n} of {total}", position=position)
    w, h = doc.page_size(0)
    (text, bbox, direction), = stamped_lines(doc, 0)
    assert text == "Page 1 of 1"
    assert direction == (1.0, 0.0)            # reads left-to-right on screen
    vertical, horizontal = position.value.split("-")
    assert (bbox.y1 < h / 4) if vertical == "top" else (bbox.y0 > 3 * h / 4)
    cx = (bbox.x0 + bbox.x1) / 2
    if horizontal == "left":
        assert bbox.x1 < w / 3
    elif horizontal == "right":
        assert bbox.x0 > 2 * w / 3
    else:
        assert abs(cx - w / 2) < 3
    assert 0 <= bbox.x0 and bbox.x1 <= w and 0 <= bbox.y0 and bbox.y1 <= h


def test_page_numbers_selected_pages_and_start(sample_pdf):
    doc = open_document(sample_pdf)
    doc.add_page_numbers([1, 2], "{n}/{total}", start=5)
    assert doc.search(0, "5/6") == []
    assert doc.search(1, "5/6") and doc.search(2, "6/6")


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_watermark_centered_and_diagonal(rotation):
    doc = new_document()
    doc.rotate_pages([0], rotation)
    doc.add_watermark([0], "CONFIDENTIAL", angle=45, opacity=0.3)
    w, h = doc.page_size(0)
    (text, bbox, direction), = stamped_lines(doc, 0)
    assert text == "CONFIDENTIAL"
    assert direction == (round(math.cos(math.pi / 4), 2), -round(math.sin(math.pi / 4), 2))
    cx, cy = (bbox.x0 + bbox.x1) / 2, (bbox.y0 + bbox.y1) / 2
    assert abs(cx - w / 2) < w * 0.05 and abs(cy - h / 2) < h * 0.05
    assert bbox.x0 >= 0 and bbox.x1 <= w and bbox.y0 >= 0 and bbox.y1 <= h
    assert bbox.width > w * 0.5               # auto-sized to be big


def test_watermark_horizontal_fixed_size(sample_pdf):
    doc = open_document(sample_pdf)
    doc.add_watermark(range(3), "DRAFT", fontsize=40, angle=0, behind=True)
    for i in range(3):
        assert doc.search(i, "DRAFT")
    with pytest.raises(ValueError):
        doc.add_watermark([0], "   ")


def test_stamps_are_undoable(sample_pdf):
    doc = open_document(sample_pdf)
    snap = doc.snapshot()
    doc.add_watermark([0], "DRAFT")
    doc.add_page_numbers([0])
    doc.restore(snap)
    assert doc.search(0, "DRAFT") == []


# ---- protection --------------------------------------------------------------------

def test_protect_with_open_password(sample_pdf, tmp_path):
    doc = open_document(sample_pdf)
    assert doc.protection() is None
    doc.protect(open_password="s3cret")
    assert "AES" in doc.protection()
    out = str(tmp_path / "locked.pdf")
    doc.save(out)
    with pytest.raises(PasswordRequired):
        open_document(out)
    again = open_document(out, password="s3cret")
    assert again.page_count == 3


def test_restrictions_without_open_password(sample_pdf, tmp_path):
    doc = open_document(sample_pdf)
    doc.protect(owner_password="boss", allow=["print"])
    out = str(tmp_path / "restricted.pdf")
    doc.save(out)
    with pymupdf.open(out) as d:
        assert not d.needs_pass                       # anyone can open it
        assert d.permissions & pymupdf.PDF_PERM_PRINT
        assert not d.permissions & pymupdf.PDF_PERM_COPY
        assert not d.permissions & pymupdf.PDF_PERM_MODIFY
        assert d.authenticate("boss")                 # owner unlocks everything


def test_protect_undo_redo_and_unprotect(sample_pdf, tmp_path):
    doc = open_document(sample_pdf)
    before = doc.snapshot()
    doc.protect(open_password="pw1")
    after = doc.snapshot()
    doc.restore(before)
    assert doc.protection() is None
    doc.restore(after)                                # needs the remembered password
    assert doc.protection() is not None
    doc.unprotect()
    out = str(tmp_path / "open.pdf")
    doc.save(out)
    assert open_document(out).protection() is None


def test_change_password_on_already_protected_file(tmp_path):
    path = make_pdf(tmp_path / "p.pdf", ["X"], password="old")
    doc = open_document(path, password="old")
    doc.protect(open_password="new")
    doc.save()
    with pytest.raises(PasswordRequired):
        open_document(path, password="old")
    assert open_document(path, password="new").page_count == 1


def test_protect_validation(sample_pdf):
    doc = open_document(sample_pdf)
    with pytest.raises(ValueError):
        doc.protect()
    with pytest.raises(ValueError):
        doc.protect(open_password="x", allow=["fly"])


def test_saving_a_protected_file_keeps_its_password(tmp_path):
    # Regression: Folio used to save protected files without their password.
    path = make_pdf(tmp_path / "p.pdf", ["X"], password="pw")
    doc = open_document(path, password="pw")
    doc.rotate_pages([0], 90)
    doc.save()
    with pytest.raises(PasswordRequired):
        open_document(path)
    assert open_document(path, password="pw").page_rotation(0) == 90


def test_saving_keeps_restrictions_when_owner_password_unknown(tmp_path):
    path = str(tmp_path / "r.pdf")
    d = pymupdf.open()
    d.new_page()
    d.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="",
           permissions=pymupdf.PDF_PERM_PRINT)
    doc = open_document(path)
    assert "restricted" in doc.protection()
    doc.save()
    with pymupdf.open(path) as d:
        assert not d.needs_pass
        assert d.permissions & pymupdf.PDF_PERM_PRINT
        assert not d.permissions & pymupdf.PDF_PERM_COPY


def test_opening_with_owner_password_keeps_file_locked(tmp_path):
    path = str(tmp_path / "o.pdf")
    d = pymupdf.open()
    d.new_page()
    d.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="user")
    doc = open_document(path, password="owner")
    doc.save()
    with pytest.raises(PasswordRequired):
        open_document(path)
    assert open_document(path, password="owner").page_count == 1
