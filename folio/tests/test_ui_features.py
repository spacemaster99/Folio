"""UI tests for replace/combine/protect/page numbers/watermark/links/printing."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QPageLayout
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QFileDialog, QMessageBox

from folio.engine import open_document
from folio.ui import dialogs, main_window
from folio.ui.main_window import MainWindow
from folio.ui.page_view import Tool
from folio.ui.printing import print_pages, suggested_orientation


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


def make_pdf(path, labels, sizes=None, links=False):
    d = pymupdf.open()
    for n, label in enumerate(labels):
        w, h = (sizes or {}).get(n, (612, 792))
        d.new_page(width=w, height=h).insert_text((72, 100), f"{label} heading", fontsize=20)
    if links:
        d[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(72, 200, 300, 230),
                          "page": len(labels) - 1})
        d[0].insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 300, 300, 330),
                          "uri": "https://example.org/"})
    d.save(path)
    return str(path)


def labels(doc):
    out = []
    for i in range(doc.page_count):
        t = " ".join(w.text for w in doc.words(i))
        out.append(t.split(" heading")[0] if " heading" in t else t)
    return out


@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    # Never block on a modal box in tests.
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    w = MainWindow()
    w.resize(1200, 900)
    w.show()
    path = make_pdf(tmp_path / "main.pdf", ["A1", "A2", "A3"], links=True)
    assert w.open_path(path)
    w.view.set_zoom(1.0)
    w.view.go_to_page(0)
    qapp.processEvents()
    yield w
    if w.session:
        w.session.undo_stack.setClean()
    w.close()


def accept_dialog(monkeypatch, cls, configure=None):
    def fake_exec(self):
        if configure:
            configure(self)
        return QDialog.Accepted
    monkeypatch.setattr(cls, "exec", fake_exec)


# ---- replace & combine ---------------------------------------------------------

def test_replace_pages_flow(win, tmp_path, monkeypatch):
    other = make_pdf(tmp_path / "other.pdf", ["B1", "B2"])
    monkeypatch.setattr(QFileDialog, "getOpenFileName",
                        staticmethod(lambda *a, **k: (other, "")))

    def configure(dlg):
        dlg.first.setValue(2)
        dlg.last.setValue(3)
        dlg.src_first.setValue(1)
        dlg.src_last.setValue(2)
        assert "2 pages will be removed and 2 pages inserted" in dlg.summary.text()
    accept_dialog(monkeypatch, dialogs.ReplacePagesDialog, configure)
    win.replace_pages()
    assert labels(win.session.document) == ["A1", "B1", "B2"]
    assert win.thumbs.count() == 3
    win.act_undo.trigger()
    assert labels(win.session.document) == ["A1", "A2", "A3"]


def test_replace_pages_from_protected_file_asks_password(win, tmp_path, monkeypatch):
    d = pymupdf.open()
    d.new_page().insert_text((72, 100), "S1 heading", fontsize=20)
    other = str(tmp_path / "locked.pdf")
    d.save(other, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="pw", user_pw="pw")
    monkeypatch.setattr(QFileDialog, "getOpenFileName",
                        staticmethod(lambda *a, **k: (other, "")))
    asked = []
    monkeypatch.setattr(main_window.QInputDialog, "getText",
                        staticmethod(lambda *a, **k: (asked.append(1) or "pw", True)))
    accept_dialog(monkeypatch, dialogs.ReplacePagesDialog,
                  lambda dlg: (dlg.first.setValue(1), dlg.last.setValue(1)))
    win.replace_pages()
    assert asked == [1]
    assert labels(win.session.document) == ["S1", "A2", "A3"]


def test_replace_dialog_rejects_reversed_range(qapp):
    dlg = dialogs.ReplacePagesDialog(5, 0, 0, "/x/other.pdf", 3)
    dlg.first.setValue(4)
    dlg.last.setValue(2)
    assert not dlg.buttons.button(QDialogButtonBox.Ok).isEnabled()


def test_combine_flow(win, tmp_path, monkeypatch):
    a = make_pdf(tmp_path / "a.pdf", ["C1"])
    b = make_pdf(tmp_path / "b.pdf", ["D1", "D2"])

    def configure(dlg):
        for p in (a, b):
            dlg._add(p)
        dlg.list.setCurrentRow(1)
        dlg.move(-1)                     # b before a
        assert dlg.paths() == [b, a]
    accept_dialog(monkeypatch, dialogs.CombineDialog, configure)
    win.combine_dialog()
    assert labels(win.session.document) == ["D1", "D2", "C1"]
    assert win.session.path is None
    assert "Untitled" in win.windowTitle()


# ---- page numbers & watermark ------------------------------------------------------

def test_page_numbers_flow(win, monkeypatch):
    def configure(dlg):
        dlg.template.setEditText("Page {n} of {total}")
        assert dlg.preview.text() == "Page 1 of 3"
        dlg.template.setEditText("{oops}")
        assert not dlg.buttons.button(QDialogButtonBox.Ok).isEnabled()
        dlg.template.setEditText("Page {n} of {total}")
    accept_dialog(monkeypatch, dialogs.PageNumbersDialog, configure)
    win.page_numbers_dialog()
    doc = win.session.document
    assert doc.search(0, "Page 1 of 3") and doc.search(2, "Page 3 of 3")
    win.act_undo.trigger()
    assert not doc.search(0, "Page 1 of 3")


def test_watermark_flow_selected_pages(win, monkeypatch):
    win.thumbs.clearSelection()
    win.thumbs.item(1).setSelected(True)

    def configure(dlg):
        dlg.text.setEditText("SECRET")
        dlg.range.sel.setChecked(True)
    accept_dialog(monkeypatch, dialogs.WatermarkDialog, configure)
    win.watermark_dialog()
    doc = win.session.document
    assert [bool(doc.search(i, "SECRET")) for i in range(3)] == [False, True, False]


# ---- protection ---------------------------------------------------------------------

def test_protect_dialog_validation(qapp):
    dlg = dialogs.ProtectDialog(None)
    ok = dlg.buttons.button(QDialogButtonBox.Ok)
    assert not ok.isEnabled()
    dlg.open_pw.setText("abc")
    dlg.open_pw2.setText("abd")
    assert not ok.isEnabled() and "match" in dlg.error.text()
    dlg.open_pw2.setText("abc")
    assert ok.isEnabled()
    dlg.restrict_box.setChecked(True)
    dlg.owner_pw.setText("abc")
    dlg.owner_pw2.setText("abc")
    assert not ok.isEnabled()                 # same as open password
    dlg.owner_pw.setText("boss")
    dlg.owner_pw2.setText("boss")
    assert ok.isEnabled()
    open_pw, owner, allow = dlg.values()
    assert (open_pw, owner) == ("abc", "boss") and set(allow) == {"print", "forms"}


def test_protect_flow_and_lock_indicator(win, tmp_path, monkeypatch):
    def configure(dlg):
        dlg.open_pw.setText("pw")
        dlg.open_pw2.setText("pw")
    accept_dialog(monkeypatch, dialogs.ProtectDialog, configure)
    win.protect_dialog()
    assert "Protected" in win.lock_label.text()
    out = str(tmp_path / "saved.pdf")
    assert win._save_to(out)
    with pymupdf.open(out) as d:
        assert d.needs_pass
    win.act_undo.trigger()
    assert win.lock_label.text() == ""


# ---- links ---------------------------------------------------------------------------

def click(view, page, x, y):
    item = view.items[page]
    pos = view.mapFromScene(item.mapToScene(QPointF(x, y)))
    for kind, buttons in ((QEvent.MouseButtonPress, Qt.LeftButton),
                          (QEvent.MouseButtonRelease, Qt.NoButton)):
        ev = QMouseEvent(kind, QPointF(pos), QPointF(view.viewport().mapToGlobal(pos)),
                         Qt.LeftButton, buttons, Qt.NoModifier)
        QApplication.sendEvent(view.viewport(), ev)


def test_internal_link_jumps_to_page(win, qapp):
    win.tool_actions[Tool.SELECT].trigger()
    click(win.view, 0, 150, 215)
    qapp.processEvents()
    assert win.view.current_page() == 2


def test_external_link_is_confirmed_then_opened(win, monkeypatch):
    opened = []
    monkeypatch.setattr(main_window.QDesktopServices, "openUrl",
                        staticmethod(lambda url: opened.append(url.toString())))
    win.tool_actions[Tool.SELECT].trigger()
    click(win.view, 0, 150, 315)
    assert opened == ["https://example.org/"]


# ---- printing ----------------------------------------------------------------------------

def printed_image_boxes(pdf_path):
    with pymupdf.open(pdf_path) as d:
        out = []
        for page in d:
            (info,) = page.get_image_info()
            out.append((page.rect, pymupdf.Rect(info["bbox"])))
        return out


@pytest.mark.parametrize("paper", ["portrait", "landscape"])
def test_printing_fills_paper_whatever_the_page_orientation(qapp, tmp_path, paper):
    src = make_pdf(tmp_path / "mixed.pdf", ["P", "L", "R"],
                   sizes={1: (792, 612)})
    doc = open_document(src)
    doc.rotate_pages([2], 90)            # a portrait page displayed as landscape
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    out = str(tmp_path / f"printed-{paper}.pdf")
    printer.setOutputFileName(out)
    printer.setResolution(72)
    printer.setPageOrientation(QPageLayout.Portrait if paper == "portrait" else QPageLayout.Landscape)
    print_pages(doc, printer, [0, 1, 2])
    boxes = printed_image_boxes(out)
    assert len(boxes) == 3
    for sheet, img in boxes:
        # Each page fills most of the sheet in its long direction.
        long_sheet = max(sheet.width, sheet.height)
        long_img = max(img.width, img.height)
        assert long_img > 0.85 * long_sheet
        assert (img.width > img.height) == (sheet.width > sheet.height)


def test_suggested_orientation(tmp_path):
    doc = open_document(make_pdf(tmp_path / "x.pdf", ["a", "b", "c"],
                                 sizes={0: (792, 612), 1: (792, 612)}))
    assert suggested_orientation(doc, range(3)) == QPageLayout.Landscape
    assert suggested_orientation(doc, [2]) == QPageLayout.Portrait


# ---- OCR ------------------------------------------------------------------------------

def test_ocr_flow_makes_scan_searchable_and_undoable(qapp, tmp_path, monkeypatch):
    from test_ocr import make_scan
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    w = MainWindow()
    w.show()
    assert w.open_path(make_scan(tmp_path / "scan.pdf", [0, 90]))
    assert "scanned document" in w.statusBar().currentMessage()

    def configure(dlg):
        assert dlg.language.currentData() == "eng"
        assert dlg.skip_text.isChecked()
    accept_dialog(monkeypatch, dialogs.OcrDialog, configure)
    w.ocr_dialog()
    doc = w.session.document
    assert doc.has_text(0) and doc.has_text(1)
    assert "Recognized" in w.statusBar().currentMessage()
    w.search_box.setText("Invoice")
    w._search_enter()
    assert w.search_label.text() == "1 of 2"

    # Running again skips pages that now have text.
    infos = []
    monkeypatch.setattr(QMessageBox, "information",
                        staticmethod(lambda *a, **k: infos.append(a[2])))
    w.ocr_dialog()
    assert infos and "already have text" in infos[0]

    w.act_undo.trigger()
    assert not doc.has_text(0)
    w.session.undo_stack.setClean()
    w.close()
