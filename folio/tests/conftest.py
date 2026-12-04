import pymupdf
import pytest


def make_sample_pdf(path):
    """Three pages of text; page 0 also has a text field, checkbox and combo."""
    doc = pymupdf.open()
    for n in range(3):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 100), f"Page {n + 1} heading", fontsize=20)
        page.insert_text((72, 140), "The quick brown fox jumps over the lazy dog.", fontsize=12)

    page = doc[0]
    w = pymupdf.Widget()
    w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    w.field_name = "full_name"
    w.rect = pymupdf.Rect(72, 200, 300, 220)
    w.field_value = ""
    page.add_widget(w)

    w = pymupdf.Widget()
    w.field_type = pymupdf.PDF_WIDGET_TYPE_CHECKBOX
    w.field_name = "agree"
    w.rect = pymupdf.Rect(72, 240, 86, 254)
    w.field_value = False
    page.add_widget(w)

    w = pymupdf.Widget()
    w.field_type = pymupdf.PDF_WIDGET_TYPE_COMBOBOX
    w.field_name = "color"
    w.rect = pymupdf.Rect(72, 270, 200, 290)
    w.choice_values = ["Red", "Green", "Blue"]
    w.field_value = "Red"
    page.add_widget(w)

    doc.save(path)
    doc.close()
    return str(path)


@pytest.fixture
def sample_pdf(tmp_path):
    return make_sample_pdf(tmp_path / "sample.pdf")
