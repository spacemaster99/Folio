import os
import pymupdf
import pytest

from folio.engine import AnnotKind, FieldType, Rect, new_document, open_document
from folio.engine.base import PasswordRequired


def page_headings(path):
    with pymupdf.open(path) as d:
        return [p.get_text().splitlines()[0] for p in d]


def test_open_and_render(sample_pdf):
    doc = open_document(sample_pdf)
    assert doc.page_count == 3
    assert doc.page_size(0) == (612, 792)
    img = doc.render(0, 1.0)
    assert (img.width, img.height) == (612, 792)
    assert len(img.samples) == img.stride * img.height
    assert not doc.modified


def test_new_document_has_one_page():
    doc = new_document()
    assert doc.page_count == 1 and not doc.modified


def test_move_page_forward_and_back(sample_pdf, tmp_path):
    doc = open_document(sample_pdf)
    doc.move_page(0, 2)
    out = tmp_path / "a.pdf"
    doc.save(str(out))
    assert page_headings(out) == ["Page 2 heading", "Page 3 heading", "Page 1 heading"]
    doc.move_page(2, 0)
    doc.save(str(out))
    assert page_headings(out) == ["Page 1 heading", "Page 2 heading", "Page 3 heading"]
    doc.move_page(0, 1)
    doc.save(str(out))
    assert page_headings(out) == ["Page 2 heading", "Page 1 heading", "Page 3 heading"]


def test_delete_rotate_insert(sample_pdf, tmp_path):
    doc = open_document(sample_pdf)
    doc.rotate_pages([1], 90)
    assert doc.page_rotation(1) == 90
    assert doc.page_size(1) == (792, 612)
    doc.delete_pages([0])
    assert doc.page_count == 2
    doc.insert_blank_page(1)
    assert doc.page_count == 3
    added = doc.insert_pdf(sample_pdf)
    assert added == 3 and doc.page_count == 6
    with pytest.raises(ValueError):
        doc.delete_pages(range(6))


def test_extract_pages(sample_pdf, tmp_path):
    doc = open_document(sample_pdf)
    out = tmp_path / "x.pdf"
    doc.extract_pages([2, 0], str(out))
    assert page_headings(out) == ["Page 3 heading", "Page 1 heading"]


def test_save_over_original(sample_pdf):
    doc = open_document(sample_pdf)
    doc.rotate_pages([0], 180)
    assert doc.modified
    doc.save()
    assert not doc.modified
    doc.close()
    assert open_document(sample_pdf).page_rotation(0) == 180


def test_words_and_search_in_display_space_on_rotated_page(sample_pdf):
    doc = open_document(sample_pdf)
    before = doc.search(0, "quick")[0]
    doc.rotate_pages([0], 90)
    after = doc.search(0, "quick")[0]
    w, h = doc.page_size(0)
    # On a 90° page the text runs top-to-bottom near the right edge.
    assert after.height > after.width
    assert 0 <= after.x0 < after.x1 <= w and 0 <= after.y0 < after.y1 <= h
    assert before.width > before.height
    assert any(word.text == "quick" for word in doc.words(0))


def test_annotations_roundtrip(sample_pdf, tmp_path):
    doc = open_document(sample_pdf)
    rects = doc.search(0, "quick brown")
    doc.add_text_markup(0, AnnotKind.HIGHLIGHT, rects)
    note = doc.add_note(0, 400, 100, "Check this")
    doc.add_freetext(0, Rect(300, 300, 500, 340), "Hello box")
    doc.add_shape(0, AnnotKind.RECT, Rect(50, 400, 200, 500))
    doc.add_shape(0, AnnotKind.ELLIPSE, Rect(250, 400, 400, 500))
    doc.add_ink(0, [[(50, 600), (100, 650), (150, 600)]])
    kinds = sorted(a.kind.value for a in doc.annotations(0))
    assert kinds == sorted(["highlight", "note", "freetext", "rect", "ellipse", "ink"])

    doc.set_annotation_contents(0, note, "Edited")
    out = tmp_path / "annots.pdf"
    doc.save(str(out))
    doc2 = open_document(str(out))
    notes = [a for a in doc2.annotations(0) if a.kind == AnnotKind.NOTE]
    assert notes[0].contents == "Edited"
    doc2.delete_annotation(0, notes[0].id)
    assert len(doc2.annotations(0)) == 5


def test_annotation_on_rotated_page_lands_where_requested(sample_pdf):
    doc = open_document(sample_pdf)
    doc.rotate_pages([0], 270)
    target = Rect(100, 100, 200, 150)
    doc.add_shape(0, AnnotKind.RECT, target)
    got = doc.annotations(0)[0].rect
    # Border width pads the rect slightly.
    assert abs(got.x0 - 100) < 3 and abs(got.y0 - 100) < 3
    assert abs(got.x1 - 200) < 3 and abs(got.y1 - 150) < 3


def test_redaction_removes_text(sample_pdf):
    doc = open_document(sample_pdf)
    r = doc.search(1, "lazy dog")[0]
    doc.mark_redaction(1, r)
    assert doc.apply_redactions() == 1
    assert doc.search(1, "lazy dog") == []
    assert doc.search(1, "quick") != []


def test_forms(sample_pdf, tmp_path):
    doc = open_document(sample_pdf)
    fields = {f.name: f for f in doc.form_fields()}
    assert fields["full_name"].type == FieldType.TEXT
    assert fields["agree"].type == FieldType.CHECKBOX and fields["agree"].value is False
    assert fields["color"].options == ["Red", "Green", "Blue"]

    doc.set_field_value(0, fields["full_name"].id, "Ada Lovelace")
    doc.set_field_value(0, fields["agree"].id, True)
    doc.set_field_value(0, fields["color"].id, "Blue")
    out = tmp_path / "filled.pdf"
    doc.save(str(out))

    fields = {f.name: f for f in open_document(str(out)).form_fields()}
    assert fields["full_name"].value == "Ada Lovelace"
    assert fields["agree"].value is True
    assert fields["color"].value == "Blue"


def test_snapshot_restore(sample_pdf):
    doc = open_document(sample_pdf)
    snap = doc.snapshot()
    doc.delete_pages([0, 1])
    assert doc.page_count == 1
    doc.restore(snap)
    assert doc.page_count == 3


def test_metadata(sample_pdf):
    doc = open_document(sample_pdf)
    doc.set_metadata({"title": "Report", "author": "Me"})
    assert doc.metadata()["title"] == "Report"


def test_password(tmp_path):
    path = tmp_path / "locked.pdf"
    d = pymupdf.open()
    d.new_page()
    d.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="secret")
    with pytest.raises(PasswordRequired):
        open_document(str(path))
    with pytest.raises(PasswordRequired):
        open_document(str(path), password="wrong")
    doc = open_document(str(path), password="secret")
    assert doc.page_count == 1
    doc.restore(doc.snapshot())  # must re-authenticate transparently
    assert doc.page_count == 1


def test_insert_image(sample_pdf, tmp_path):
    img = tmp_path / "dot.png"
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 10, 10), False)
    pix.clear_with(200)
    pix.save(str(img))
    doc = open_document(sample_pdf)
    doc.insert_image(2, Rect(400, 600, 500, 700), str(img))
    with pymupdf.open("pdf", doc.snapshot()) as d:
        assert len(d[2].get_images()) == 1


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_inserted_image_is_upright_on_rotated_pages(tmp_path, rotation):
    img = tmp_path / "half.png"
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    pix.clear_with(255)
    for y in range(20):
        for x in range(40):
            pix.set_pixel(x, y, (255, 0, 0))  # top half red
    pix.save(str(img))
    doc = new_document()
    doc.rotate_pages([0], rotation)
    doc.insert_image(0, Rect(100, 100, 300, 300), str(img))
    r = doc.render(0, 1.0)

    def px(x, y):
        o = y * r.stride + x * 3
        return tuple(r.samples[o:o + 3])

    assert px(200, 120) == (255, 0, 0)
    assert px(200, 280) == (255, 255, 255)


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="needs /proc")
def test_open_does_not_hold_the_file_open(sample_pdf):
    # Windows can't replace a file that is still open, which broke "Save".
    doc = open_document(sample_pdf)
    held = [os.readlink(f"/proc/self/fd/{fd}") for fd in os.listdir("/proc/self/fd")
            if os.path.islink(f"/proc/self/fd/{fd}")]
    assert os.path.realpath(sample_pdf) not in held
    doc.save()
