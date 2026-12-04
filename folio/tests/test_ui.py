"""End-to-end UI tests. Run headless with QT_QPA_PLATFORM=offscreen."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox

from folio.engine import AnnotKind, open_document
from folio.ui import page_view
from folio.ui.main_window import MainWindow
from folio.ui.page_view import Tool


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp, sample_pdf):
    w = MainWindow()
    w.resize(1200, 900)
    w.show()
    assert w.open_path(sample_pdf)
    w.view.set_zoom(1.0)
    w.view.go_to_page(0)
    qapp.processEvents()
    yield w
    w.session.undo_stack.setClean()  # skip the "save changes?" prompt
    w.close()


def vpos(view, page, x, y):
    item = view.items[page]
    return view.mapFromScene(item.mapToScene(QPointF(x, y)))


def send(view, kind, pos, buttons):
    button = Qt.LeftButton if kind != QEvent.MouseMove else Qt.NoButton
    ev = QMouseEvent(kind, QPointF(pos), QPointF(view.viewport().mapToGlobal(pos)),
                     button, buttons, Qt.NoModifier)
    QApplication.sendEvent(view.viewport(), ev)


def drag(view, page, a, b, steps=8):
    pa, pb = vpos(view, page, *a), vpos(view, page, *b)
    send(view, QEvent.MouseButtonPress, pa, Qt.LeftButton)
    for i in range(1, steps + 1):
        t = i / steps
        p = pa + (pb - pa) * t
        send(view, QEvent.MouseMove, p, Qt.LeftButton)
    send(view, QEvent.MouseButtonRelease, pb, Qt.NoButton)


def click(view, page, x, y):
    p = vpos(view, page, x, y)
    send(view, QEvent.MouseButtonPress, p, Qt.LeftButton)
    send(view, QEvent.MouseButtonRelease, p, Qt.NoButton)


def kinds(win, page=0):
    return [a.kind for a in win.session.document.annotations(page)]


def test_opens_document(win):
    assert win.session.document.page_count == 3
    assert win.thumbs.count() == 3
    assert len(win.forms._editors) == 3
    assert "sample.pdf" in win.windowTitle()


def test_highlight_by_dragging_over_text_then_undo_redo(win):
    win.tool_actions[Tool.HIGHLIGHT].trigger()
    quick = win.session.document.search(0, "quick")[0]
    brown = win.session.document.search(0, "brown")[0]
    drag(win.view, 0, (quick.x0 + 1, (quick.y0 + quick.y1) / 2),
         (brown.x1 - 1, (brown.y0 + brown.y1) / 2))
    assert kinds(win) == [AnnotKind.HIGHLIGHT]
    assert win.session.dirty and "•" in win.windowTitle()
    win.act_undo.trigger()
    assert kinds(win) == []
    win.act_redo.trigger()
    assert kinds(win) == [AnnotKind.HIGHLIGHT]


def test_shapes_ink_and_redaction(win):
    win.tool_actions[Tool.RECT].trigger()
    drag(win.view, 0, (300, 400), (450, 500))
    win.tool_actions[Tool.ELLIPSE].trigger()
    drag(win.view, 0, (300, 520), (450, 600))
    win.tool_actions[Tool.INK].trigger()
    drag(win.view, 0, (100, 650), (250, 700))
    assert kinds(win) == [AnnotKind.RECT, AnnotKind.ELLIPSE, AnnotKind.INK]

    win.tool_actions[Tool.REDACT].trigger()
    lazy = win.session.document.search(0, "lazy dog")[0]
    drag(win.view, 0, (lazy.x0 - 1, lazy.y0 - 1), (lazy.x1 + 1, lazy.y1 + 1))
    assert AnnotKind.REDACT in kinds(win)


def test_note_and_textbox(win, monkeypatch):
    monkeypatch.setattr(page_view.QInputDialog, "getMultiLineText",
                        staticmethod(lambda *a, **k: ("Typed text", True)))
    win.tool_actions[Tool.NOTE].trigger()
    click(win.view, 0, 500, 120)
    win.tool_actions[Tool.FREETEXT].trigger()
    drag(win.view, 0, (320, 300), (520, 340))
    annots = win.session.document.annotations(0)
    assert [a.kind for a in annots] == [AnnotKind.NOTE, AnnotKind.FREETEXT]
    assert all(a.contents == "Typed text" for a in annots)
    assert win.comments.count() == 2


def test_select_and_delete_annotation(win):
    win.tool_actions[Tool.RECT].trigger()
    drag(win.view, 0, (300, 400), (450, 500))
    win.tool_actions[Tool.SELECT].trigger()
    click(win.view, 0, 375, 450)
    assert win.view.selected_annot is not None
    assert win.act_delete.isEnabled()
    win.act_delete.trigger()
    assert kinds(win) == []


def test_text_selection_copy(win, qapp):
    win.tool_actions[Tool.TEXT].trigger()
    quick = win.session.document.search(0, "quick")[0]
    fox = win.session.document.search(0, "fox")[0]
    y = (quick.y0 + quick.y1) / 2
    drag(win.view, 0, (quick.x0 + 1, y), (fox.x1 - 1, y))
    assert win.view.selected_text() == "quick brown fox"
    win.act_copy.trigger()
    assert qapp.clipboard().text() == "quick brown fox"


def headings(doc):
    return [doc.search(i, f"Page {n} heading") != [] for i in range(doc.page_count)
            for n in [i + 1]]


def test_page_operations(win, monkeypatch):
    doc = win.session.document
    win.move_page(0, 2)
    first = [next(n for n in (1, 2, 3) if doc.search(i, f"Page {n} heading")) for i in range(3)]
    assert first == [2, 3, 1]
    assert win.thumbs.count() == 3

    win.thumbs.setCurrentRow(1)
    win.act_rot_right.trigger()
    assert doc.page_rotation(1) == 90

    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    win.thumbs.clearSelection()
    win.thumbs.item(0).setSelected(True)
    win.act_del_pages.trigger()
    assert doc.page_count == 2 and win.thumbs.count() == 2
    assert win.page_total.text() == "of 2"

    win.act_blank.trigger()
    assert doc.page_count == 3
    for _ in range(4):
        win.act_undo.trigger()
    assert doc.page_count == 3
    assert [next(n for n in (1, 2, 3) if doc.search(i, f"Page {n} heading")) for i in range(3)] == [1, 2, 3]


def test_fill_form_from_panel_and_click_field(win):
    doc = win.session.document
    fields = {f.name: f for f in doc.form_fields()}
    editor = win.forms._editors[(0, fields["full_name"].id)]
    assert isinstance(editor, QLineEdit)
    editor.setText("Grace Hopper")
    editor.editingFinished.emit()
    win.forms._editors[(0, fields["agree"].id)].setChecked(True)
    win.forms._editors[(0, fields["color"].id)].setCurrentText("Green")
    values = {f.name: f.value for f in doc.form_fields()}
    assert values == {"full_name": "Grace Hopper", "agree": True, "color": "Green"}
    win.act_undo.trigger()
    assert {f.name: f.value for f in doc.form_fields()}["color"] == "Red"

    # Clicking a field on the page focuses its editor in the panel.
    r = fields["full_name"].rect
    win.tool_actions[Tool.SELECT].trigger()
    seen = []
    win.view.field_clicked.connect(lambda p, i: seen.append(i))
    click(win.view, 0, (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
    assert seen == [fields["full_name"].id]


def test_search(win):
    win.search_box.setText("quick")
    win._search_enter()
    assert win.search_label.text() == "1 of 3"
    win.find_next()
    assert win.search_label.text() == "2 of 3"
    win.find_prev()
    win.find_prev()
    assert win.search_label.text() == "3 of 3"


def test_save_roundtrip(win, tmp_path):
    win.tool_actions[Tool.RECT].trigger()
    drag(win.view, 1, (100, 300), (200, 400))
    out = str(tmp_path / "out.pdf")
    assert win._save_to(out)
    assert not win.session.dirty
    assert [a.kind for a in open_document(out).annotations(1)] == [AnnotKind.RECT]
