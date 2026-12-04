"""Folio main window."""

from __future__ import annotations

import os

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QDockWidget, QFileDialog, QFormLayout,
    QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox, QSpinBox,
    QToolBar, QWidget, QSizePolicy, QStyle,
)

from folio import __version__
from folio.engine import (
    PasswordRequired, Rect, combine_files, new_document, open_document, pdf_page_count,
)
from folio.ui.dialogs import (
    CombineDialog, OcrDialog, PageNumbersDialog, ProtectDialog, ReplacePagesDialog,
    WatermarkDialog,
)
from folio.ui.page_view import PageView, Tool
from folio.ui.panels import CommentsPanel, FormsPanel, ThumbnailPanel
from folio.ui.session import DocumentSession

PDF_FILTER = "PDF documents (*.pdf);;All files (*)"

TOOLS = [
    (Tool.SELECT, "Select", "V", "Select and edit annotations, fill forms"),
    (Tool.TEXT, "Text", "T", "Select text to copy"),
    (Tool.HIGHLIGHT, "Highlight", "H", "Highlight text"),
    (Tool.UNDERLINE, "Underline", "U", "Underline text"),
    (Tool.STRIKEOUT, "Strike", "K", "Strike through text"),
    (Tool.NOTE, "Note", "N", "Add a sticky note"),
    (Tool.FREETEXT, "Text Box", "X", "Draw a text box"),
    (Tool.RECT, "Rectangle", "R", "Draw a rectangle"),
    (Tool.ELLIPSE, "Ellipse", "E", "Draw an ellipse"),
    (Tool.INK, "Draw", "D", "Freehand drawing"),
    (Tool.IMAGE, "Image", "I", "Place an image"),
    (Tool.REDACT, "Redact", "Shift+R", "Mark an area for permanent removal"),
]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.session: DocumentSession | None = None
        self.settings = QSettings("Folio", "Folio")
        self._search_term = ""
        self._hits: dict[int, list[Rect]] = {}
        self._hit_order: list[tuple[int, int]] = []
        self._hit_pos = -1

        self.view = PageView(self)
        self.setCentralWidget(self.view)
        self.setAcceptDrops(True)
        self.resize(1280, 860)

        self._build_docks()
        self._build_actions()
        self._build_menus()
        self._build_toolbars()
        self._build_statusbar()
        self._connect()
        self._set_session(None)

        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)

    # ---- construction ------------------------------------------------------
    def _build_docks(self) -> None:
        self.thumbs = ThumbnailPanel(self)
        self.comments = CommentsPanel(self)
        self.forms = FormsPanel(self)
        self.thumbs_dock = self._dock("Pages", self.thumbs, Qt.LeftDockWidgetArea)
        self.comments_dock = self._dock("Comments", self.comments, Qt.RightDockWidgetArea)
        self.forms_dock = self._dock("Form Fields", self.forms, Qt.RightDockWidgetArea)
        self.tabifyDockWidget(self.comments_dock, self.forms_dock)
        self.comments_dock.raise_()

    def _dock(self, title: str, widget: QWidget, area) -> QDockWidget:
        dock = QDockWidget(title, self)
        dock.setObjectName(title)
        dock.setWidget(widget)
        self.addDockWidget(area, dock)
        return dock

    def _action(self, text, slot=None, shortcut=None, icon=None, tip=None,
                checkable=False) -> QAction:
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        if icon is not None:
            a.setIcon(self.style().standardIcon(icon) if isinstance(icon, QStyle.StandardPixmap) else icon)
        if tip:
            a.setStatusTip(tip)
            a.setToolTip(f"{tip} ({a.shortcut().toString()})" if shortcut else tip)
        a.setCheckable(checkable)
        if slot:
            a.triggered.connect(slot)
        return a

    def _build_actions(self) -> None:
        SP = QStyle.StandardPixmap
        A = self._action
        self.act_new = A("&New", self.new_file, QKeySequence.New, SP.SP_FileIcon)
        self.act_open = A("&Open…", self.open_dialog, QKeySequence.Open, SP.SP_DialogOpenButton)
        self.act_save = A("&Save", self.save, QKeySequence.Save, SP.SP_DialogSaveButton)
        self.act_save_as = A("Save &As…", self.save_as, QKeySequence.SaveAs)
        self.act_print = A("&Print…", self.print_document, QKeySequence.Print)
        self.act_combine = A("Co&mbine Files…", self.combine_dialog,
                             tip="Combine several PDFs into one new document")
        self.act_protect = A("Pro&tect…", self.protect_dialog, "Ctrl+Shift+P",
                             tip="Add or remove a password and restrictions")
        self.act_props = A("Document P&roperties…", self.edit_properties, "Ctrl+D")
        self.act_close = A("&Close", self.close_document, QKeySequence.Close)
        self.act_quit = A("&Quit", self.close, QKeySequence.Quit)

        self.act_undo = A("&Undo", self._undo, QKeySequence.Undo, SP.SP_ArrowBack)
        self.act_redo = A("&Redo", self._redo, QKeySequence.Redo, SP.SP_ArrowForward)
        self.act_copy = A("&Copy Text", self.view.copy_selection, QKeySequence.Copy)
        self.act_delete = A("&Delete Annotation", self.view.delete_selected)
        self.act_edit_annot = A("&Edit Comment…", self._edit_selected_annot)
        self.act_find = A("&Find…", self._focus_search, QKeySequence.Find)
        self.act_find_next = A("Find &Next", self.find_next, QKeySequence.FindNext)
        self.act_find_prev = A("Find &Previous", self.find_prev, QKeySequence.FindPrevious)
        self.act_apply_redactions = A("Apply &Redactions…", self.apply_redactions)

        self.act_zoom_in = A("Zoom &In", self.view.zoom_in, QKeySequence.ZoomIn)
        self.act_zoom_out = A("Zoom &Out", self.view.zoom_out, QKeySequence.ZoomOut)
        self.act_actual = A("&Actual Size", lambda: self.view.set_zoom(1.0), "Ctrl+0")
        self.act_fit_width = A("Fit &Width", self.view.fit_width, "Ctrl+2")
        self.act_fit_page = A("Fit &Page", self.view.fit_page, "Ctrl+1")
        self.act_fields = A("Highlight &Form Fields", self._toggle_fields, checkable=True)
        self.act_fields.setChecked(True)

        self.act_rot_left = A("Rotate &Left", lambda: self.rotate(-90), "Ctrl+Shift+-",
                              tip="Rotate selected pages counter-clockwise")
        self.act_rot_right = A("Rotate &Right", lambda: self.rotate(90), "Ctrl+Shift+=",
                               tip="Rotate selected pages clockwise")
        self.act_del_pages = A("&Delete Pages", self.delete_pages, "Ctrl+Shift+D",
                               tip="Delete selected pages")
        self.act_blank = A("Insert &Blank Page", self.insert_blank)
        self.act_insert_pdf = A("&Insert Pages from File…", self.insert_from_file)
        self.act_extract = A("E&xtract Pages…", self.extract_pages)
        self.act_replace = A("Re&place Pages…", self.replace_pages,
                             tip="Replace pages with pages from another PDF")
        self.act_page_numbers = A("Add Page &Numbers…", self.page_numbers_dialog)
        self.act_ocr = A("&Recognize Text (OCR)…", self.ocr_dialog, "Ctrl+Shift+O",
                         tip="Make scanned pages searchable and selectable")
        self.act_watermark = A("Add &Watermark…", self.watermark_dialog)
        self.act_prev_page = A("Previous Page", lambda: self.view.go_to_page(self.view.current_page() - 1), "PgUp")
        self.act_next_page = A("Next Page", lambda: self.view.go_to_page(self.view.current_page() + 1), "PgDown")

        self.tool_group = QActionGroup(self)
        self.tool_actions: dict[Tool, QAction] = {}
        for tool, label, key, tip in TOOLS:
            a = A(label, lambda checked=False, t=tool: self.view.set_tool(t), key,
                  tip=tip, checkable=True)
            self.tool_group.addAction(a)
            self.tool_actions[tool] = a
        self.tool_actions[Tool.SELECT].setChecked(True)

        self.doc_actions = [
            self.act_save, self.act_save_as, self.act_print, self.act_props, self.act_close,
            self.act_copy, self.act_find, self.act_find_next, self.act_find_prev,
            self.act_apply_redactions, self.act_zoom_in, self.act_zoom_out, self.act_actual,
            self.act_fit_width, self.act_fit_page, self.act_rot_left, self.act_rot_right,
            self.act_del_pages, self.act_blank, self.act_insert_pdf, self.act_extract,
            self.act_replace, self.act_page_numbers, self.act_watermark, self.act_protect,
            self.act_ocr,
            self.act_prev_page, self.act_next_page, *self.tool_actions.values(),
        ]
        self.thumbs.context_actions = [self.act_rot_left, self.act_rot_right, None,
                                       self.act_blank, self.act_insert_pdf, self.act_replace,
                                       self.act_extract, None, self.act_del_pages]

    def _build_menus(self) -> None:
        mb = self.menuBar()
        m = mb.addMenu("&File")
        for a in (self.act_new, self.act_open, self.act_combine, None, self.act_save,
                  self.act_save_as, None, self.act_print, self.act_props, self.act_protect, None,
                  self.act_close, self.act_quit):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("&Edit")
        for a in (self.act_undo, self.act_redo, None, self.act_copy, self.act_edit_annot,
                  self.act_delete, None, self.act_find, self.act_find_next, self.act_find_prev,
                  None, self.act_apply_redactions):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("&View")
        for a in (self.act_zoom_in, self.act_zoom_out, self.act_actual, self.act_fit_width,
                  self.act_fit_page, None, self.act_prev_page, self.act_next_page, None,
                  self.act_fields):
            m.addSeparator() if a is None else m.addAction(a)
        m.addSeparator()
        for d in (self.thumbs_dock, self.comments_dock, self.forms_dock):
            m.addAction(d.toggleViewAction())
        m = mb.addMenu("&Pages")
        for a in (self.act_rot_left, self.act_rot_right, None, self.act_blank,
                  self.act_insert_pdf, self.act_replace, self.act_extract, None,
                  self.act_page_numbers, self.act_watermark, None, self.act_del_pages):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("&Tools")
        for a in self.tool_actions.values():
            m.addAction(a)
        m.addSeparator()
        m.addAction(self.act_ocr)
        m = mb.addMenu("&Help")
        m.addAction(self._action("&About Folio", self.about))

    def _build_toolbars(self) -> None:
        tb = QToolBar("Main", self)
        tb.setObjectName("main_toolbar")
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        for a in (self.act_open, self.act_save, None, self.act_undo, self.act_redo, None,
                  self.act_zoom_out, self.act_zoom_in):
            tb.addSeparator() if a is None else tb.addAction(a)
        self.zoom_box = QComboBox()
        self.zoom_box.setEditable(True)
        self.zoom_box.addItems(["50%", "75%", "100%", "125%", "150%", "200%", "300%", "400%",
                                "Fit Width", "Fit Page"])
        self.zoom_box.setMinimumContentsLength(7)
        self.zoom_box.textActivated.connect(self._zoom_from_box)
        tb.addWidget(self.zoom_box)
        tb.addSeparator()
        tb.addAction(self.act_rot_left)
        tb.addAction(self.act_rot_right)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Find in document…")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.setMaximumWidth(260)
        self.search_box.returnPressed.connect(self._search_enter)
        self.search_box.textChanged.connect(self._search_cleared)
        tb.addWidget(self.search_box)
        self.search_label = QLabel()
        self.search_label.setMinimumWidth(70)
        tb.addWidget(self.search_label)
        tb.addAction(self.act_find_prev)
        tb.addAction(self.act_find_next)
        self.addToolBar(tb)

        tools = QToolBar("Tools", self)
        tools.setObjectName("tools_toolbar")
        tools.setToolButtonStyle(Qt.ToolButtonTextOnly)
        for a in self.tool_actions.values():
            tools.addAction(a)
        self.addToolBarBreak()
        self.addToolBar(tools)

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        self.lock_label = QLabel()
        sb.addPermanentWidget(self.lock_label)
        self.page_spin = QSpinBox()
        self.page_spin.setMinimum(1)
        self.page_spin.setKeyboardTracking(False)
        self.page_spin.valueChanged.connect(lambda v: self.view.go_to_page(v - 1))
        self.page_total = QLabel()
        sb.addPermanentWidget(QLabel("Page"))
        sb.addPermanentWidget(self.page_spin)
        sb.addPermanentWidget(self.page_total)

    def _connect(self) -> None:
        v = self.view
        v.current_page_changed.connect(self._on_page_changed)
        v.zoom_changed.connect(lambda z: self.zoom_box.setEditText(f"{round(z * 100)}%"))
        v.status_message.connect(lambda m: self.statusBar().showMessage(m, 5000))
        v.annotation_selected.connect(self._on_annot_selected)
        v.field_clicked.connect(self._on_field_clicked)
        v.external_link.connect(self._open_external_link)
        self.thumbs.page_activated.connect(v.go_to_page)
        self.thumbs.page_moved.connect(self.move_page)
        self.comments.annotation_activated.connect(self._goto_annotation)
        self.forms.field_activated.connect(self._goto_field)

    # ---- session management -------------------------------------------------
    def _set_session(self, session: DocumentSession | None) -> None:
        old = self.session
        self.session = session
        for a in self.doc_actions:
            a.setEnabled(session is not None)
        self.act_delete.setEnabled(False)
        self.act_edit_annot.setEnabled(False)
        if session is not None:
            st = session.undo_stack
            st.canUndoChanged.connect(self.act_undo.setEnabled)
            st.canRedoChanged.connect(self.act_redo.setEnabled)
            st.undoTextChanged.connect(self._on_undo_text)
            st.redoTextChanged.connect(self._on_redo_text)
            session.dirty_changed.connect(self._update_title)
            session.changed.connect(self._on_doc_changed)
        self.act_undo.setEnabled(False)
        self.act_redo.setEnabled(False)
        self._on_undo_text("")
        self._on_redo_text("")
        self.view.set_session(session)
        self.thumbs.set_session(session)
        self.comments.set_session(session)
        self.forms.set_session(session)
        self._clear_search()
        if old is not None:
            old.close()
            old.deleteLater()
        self._update_page_widgets()
        self._update_title()
        if session is not None:
            self.view.fit_width()
            fields = session.document.form_fields()
            doc = session.document
            if doc.page_count and not any(doc.has_text(i) for i in range(min(doc.page_count, 5))):
                self.statusBar().showMessage(
                    "This looks like a scanned document. Tools ▸ Recognize Text makes it "
                    "searchable.", 10000)
            if fields:
                self.forms_dock.raise_()
                self.statusBar().showMessage(
                    f"This document has {len(fields)} form field(s). Fill them in on the right.", 8000)

    def _undo(self) -> None:
        if self.session is not None:
            self.session.undo_stack.undo()

    def _redo(self) -> None:
        if self.session is not None:
            self.session.undo_stack.redo()

    def _on_undo_text(self, text: str) -> None:
        self.act_undo.setToolTip(f"Undo {text}".strip())

    def _on_redo_text(self, text: str) -> None:
        self.act_redo.setToolTip(f"Redo {text}".strip())

    def _update_title(self, *_) -> None:
        prot = self.session.document.protection() if self.session else None
        self.lock_label.setText("🔒 Protected" if prot else "")
        self.lock_label.setToolTip(prot or "")
        if self.session is None:
            self.setWindowTitle("Folio")
            return
        name = os.path.basename(self.session.path) if self.session.path else "Untitled.pdf"
        self.setWindowTitle(f"{name}{' •' if self.session.dirty else ''} — Folio")

    def _update_page_widgets(self) -> None:
        n = self.session.document.page_count if self.session else 0
        self.page_spin.blockSignals(True)
        self.page_spin.setMaximum(max(n, 1))
        self.page_spin.setEnabled(n > 0)
        self.page_spin.blockSignals(False)
        self.page_total.setText(f"of {n}" if n else "")

    def _on_doc_changed(self, structural: bool) -> None:
        self._update_title()
        if structural:
            self._update_page_widgets()
        if self._search_term:
            self._run_search(self._search_term, keep_position=True)

    def _on_page_changed(self, page: int) -> None:
        self.page_spin.blockSignals(True)
        self.page_spin.setValue(page + 1)
        self.page_spin.blockSignals(False)
        self.thumbs.set_current_page(page)

    def _maybe_save(self) -> bool:
        """Ask about unsaved changes. Returns False if the user cancelled."""
        if self.session is None or not self.session.dirty:
            return True
        name = os.path.basename(self.session.path or "Untitled.pdf")
        r = QMessageBox.question(
            self, "Unsaved changes", f"Save changes to “{name}” before closing?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    # ---- file commands --------------------------------------------------------
    def new_file(self) -> None:
        if self._maybe_save():
            self._set_session(DocumentSession(new_document()))

    def open_dialog(self) -> None:
        start = self.settings.value("last_dir", os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(self, "Open PDF", start, PDF_FILTER)
        if path:
            self.open_path(path)

    def open_path(self, path: str) -> bool:
        if not self._maybe_save():
            return False
        password = None
        while True:
            try:
                doc = open_document(path, password)
                break
            except PasswordRequired:
                password, ok = QInputDialog.getText(
                    self, "Password required",
                    f"“{os.path.basename(path)}” is protected.\n"
                    + ("Wrong password — try again:" if password else "Password:"),
                    QLineEdit.Password)
                if not ok:
                    return False
            except Exception as exc:
                QMessageBox.critical(self, "Could not open file", f"{path}\n\n{exc}")
                return False
        self.settings.setValue("last_dir", os.path.dirname(path))
        self._set_session(DocumentSession(doc))
        return True

    def save(self) -> bool:
        if self.session is None:
            return False
        if not self.session.path:
            return self.save_as()
        return self._save_to(self.session.path)

    def save_as(self) -> bool:
        if self.session is None:
            return False
        start = self.session.path or os.path.join(
            self.settings.value("last_dir", os.path.expanduser("~")), "Untitled.pdf")
        path, _ = QFileDialog.getSaveFileName(self, "Save PDF as", start, PDF_FILTER)
        if not path:
            return False
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        return self._save_to(path)

    def _save_to(self, path: str) -> bool:
        try:
            self.session.save(path)
        except Exception as exc:
            QMessageBox.critical(self, "Could not save", f"{path}\n\n{exc}")
            return False
        self._update_title()
        self.statusBar().showMessage(f"Saved {path}", 4000)
        return True

    def close_document(self) -> None:
        if self._maybe_save():
            self._set_session(None)

    def print_document(self) -> None:
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter

        from folio.ui.printing import print_pages, suggested_orientation
        doc = self.session.document
        printer = QPrinter(QPrinter.HighResolution)
        printer.setPageOrientation(suggested_orientation(doc, range(doc.page_count)))
        printer.setDocName(os.path.basename(self.session.path or "Untitled.pdf"))
        dlg = QPrintDialog(printer, self)
        dlg.setMinMax(1, doc.page_count)
        dlg.setOption(QPrintDialog.PrintCurrentPage, True)
        if dlg.exec() != QDialog.Accepted:
            return
        if printer.printRange() == QPrinter.PageRange:
            pages = range(printer.fromPage() - 1, printer.toPage())
        elif printer.printRange() == QPrinter.CurrentPage:
            pages = [self.view.current_page()]
        else:
            pages = range(doc.page_count)
        try:
            print_pages(doc, printer, list(pages))
        except Exception as exc:
            QMessageBox.warning(self, "Print", str(exc))

    def edit_properties(self) -> None:
        meta = self.session.document.metadata()
        dlg = QDialog(self)
        dlg.setWindowTitle("Document Properties")
        form = QFormLayout(dlg)
        edits = {}
        for key in ("title", "author", "subject", "keywords"):
            edits[key] = QLineEdit(meta.get(key, ""))
            form.addRow(key.capitalize(), edits[key])
        for key in ("creator", "producer"):
            form.addRow(key.capitalize(), QLabel(meta.get(key, "") or "—"))
        form.addRow("Pages", QLabel(str(self.session.document.page_count)))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        if dlg.exec() == QDialog.Accepted:
            new = {k: e.text() for k, e in edits.items()}
            if any(new[k] != meta.get(k, "") for k in new):
                self.session.apply("Edit properties", lambda d: d.set_metadata(new))

    def _with_password(self, path: str, fn):
        """Run fn(password) and ask for a password if `path` is protected.

        Returns fn's result, or None if the user cancelled or it failed.
        """
        password = None
        while True:
            try:
                return fn(password)
            except PasswordRequired:
                password, ok = QInputDialog.getText(
                    self, "Password required",
                    f"“{os.path.basename(path)}” is protected.\n"
                    + ("Wrong password — try again:" if password else "Password:"),
                    QLineEdit.Password)
                if not ok:
                    return None
            except Exception as exc:
                QMessageBox.warning(self, "Folio", str(exc))
                return None

    def combine_dialog(self, initial: list[str] | None = None) -> None:
        start = self.settings.value("last_dir", os.path.expanduser("~"))
        dlg = CombineDialog(start, initial, self)
        if dlg.exec() != QDialog.Accepted or not self._maybe_save():
            return
        passwords: dict[str, str] = {}
        doc = None
        while doc is None:
            try:
                doc = combine_files(dlg.paths(), passwords)
            except PasswordRequired as exc:
                path = str(exc)
                pw, ok = QInputDialog.getText(
                    self, "Password required",
                    f"“{os.path.basename(path)}” is protected.\n"
                    + ("Wrong password — try again:" if path in passwords else "Password:"),
                    QLineEdit.Password)
                if not ok:
                    return
                passwords[path] = pw
            except Exception as exc:
                QMessageBox.warning(self, "Combine Files", str(exc))
                return
        self._set_session(DocumentSession(doc))
        self.statusBar().showMessage(
            f"Combined {len(dlg.paths())} files into {doc.page_count} pages. "
            "Use Save As to name the new file.", 8000)
        self._update_title()

    def protect_dialog(self) -> None:
        dlg = ProtectDialog(self.session.document.protection(), self)
        result = dlg.exec()
        if result == ProtectDialog.REMOVE:
            self._run("Remove protection", lambda d: d.unprotect(), structural=False)
        elif result == QDialog.Accepted:
            open_pw, owner_pw, allow = dlg.values()
            self._run("Protect document", lambda d: d.protect(open_pw, owner_pw, allow),
                      structural=False)
            self.statusBar().showMessage("Protection is applied when you save.", 6000)
        self._update_title()

    def _open_external_link(self, target: str) -> None:
        if QMessageBox.question(
                self, "Open link",
                f"This link opens:\n\n{target}\n\nOpen it?") != QMessageBox.Yes:
            return
        url = QUrl(target) if "://" in target or target.startswith("mailto:") else \
            QUrl.fromLocalFile(os.path.join(os.path.dirname(self.session.path or ""), target))
        QDesktopServices.openUrl(url)

    # ---- page commands ----------------------------------------------------------
    def _target_pages(self) -> list[int]:
        pages = self.thumbs.selected_pages()
        return pages or [self.view.current_page()]

    def _run(self, text: str, fn, structural: bool = True):
        try:
            return self.session.apply(text, fn, structural=structural)
        except Exception as exc:
            QMessageBox.warning(self, "Folio", str(exc))
            return None

    def rotate(self, degrees: int) -> None:
        pages = self._target_pages()
        self._run("Rotate pages", lambda d: d.rotate_pages(pages, degrees))

    def delete_pages(self) -> None:
        pages = self._target_pages()
        n = len(pages)
        if QMessageBox.question(self, "Delete pages",
                                f"Delete {n} page{'s' if n > 1 else ''}?") == QMessageBox.Yes:
            self._run("Delete pages", lambda d: d.delete_pages(pages))

    def move_page(self, src: int, dst: int) -> None:
        self._run("Move page", lambda d: d.move_page(src, dst))
        self.thumbs.set_current_page(dst)

    def insert_blank(self) -> None:
        at = self.view.current_page() + 1
        w, h = self.session.document.page_size(at - 1)
        self._run("Insert blank page", lambda d: d.insert_blank_page(at, w, h))
        self.view.go_to_page(at)

    def insert_from_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Insert pages from", "", PDF_FILTER)
        if path:
            at = self.view.current_page() + 1
            n = self._with_password(path, lambda pw: self.session.apply(
                "Insert pages", lambda d: d.insert_pdf(path, at, pw), structural=True))
            if n:
                self.statusBar().showMessage(f"Inserted {n} page(s) after page {at}", 5000)

    def extract_pages(self) -> None:
        pages = self._target_pages()
        base = os.path.splitext(self.session.path or "Untitled.pdf")[0]
        path, _ = QFileDialog.getSaveFileName(
            self, "Extract pages to", f"{base}-pages.pdf", PDF_FILTER)
        if path:
            try:
                self.session.document.extract_pages(pages, path)
                self.statusBar().showMessage(f"Wrote {len(pages)} page(s) to {path}", 5000)
            except Exception as exc:
                QMessageBox.warning(self, "Folio", str(exc))

    def replace_pages(self) -> None:
        start = self.settings.value("last_dir", os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(self, "Replace pages with pages from", start,
                                              PDF_FILTER)
        if not path:
            return
        found = {}

        def count(pw):
            found["pw"] = pw
            return pdf_page_count(path, pw)
        other_count = self._with_password(path, count)
        if not other_count:
            return
        pages = self._target_pages()
        dlg = ReplacePagesDialog(self.session.document.page_count, pages[0], pages[-1],
                                 path, other_count, self)
        if dlg.exec() != QDialog.Accepted:
            return
        first, last, src_first, src_last = dlg.values()
        pw = found.get("pw")
        n = self._run("Replace pages", lambda d: d.replace_pages(
            first, last, path, src_first, src_last, pw))
        if n:
            self.view.go_to_page(first)
            self.statusBar().showMessage(
                f"Replaced pages {first + 1}–{last + 1} with {n} page(s) from "
                f"{os.path.basename(path)}", 6000)

    def page_numbers_dialog(self) -> None:
        dlg = PageNumbersDialog(self.session.document.page_count,
                                self.thumbs.selected_pages(), self)
        if dlg.exec() == QDialog.Accepted:
            v = dlg.values()
            self._run("Add page numbers", lambda d: d.add_page_numbers(**v), structural=False)

    def watermark_dialog(self) -> None:
        dlg = WatermarkDialog(self.session.document.page_count,
                              self.thumbs.selected_pages(), self)
        if dlg.exec() == QDialog.Accepted:
            v = dlg.values()
            self._run("Add watermark", lambda d: d.add_watermark(**v), structural=False)

    def ocr_dialog(self) -> None:
        from folio.engine.ocr import available_languages, language_name
        from folio.ui.ocr_runner import run_ocr
        langs = {code: language_name(code) for code in available_languages()}
        if not langs:
            QMessageBox.warning(self, "Recognize Text",
                                "No OCR language data was found. Reinstall Folio, or add "
                                ".traineddata files to the languages folder.")
            return
        doc = self.session.document
        dlg = OcrDialog(doc.page_count, self.thumbs.selected_pages(), langs,
                        self.settings.value("ocr_language", "eng"), self)
        if dlg.exec() != QDialog.Accepted:
            return
        v = dlg.values()
        self.settings.setValue("ocr_language", v["language"])
        pages = [i for i in v["pages"] if not (v["skip_text"] and doc.has_text(i))]
        if not pages:
            QMessageBox.information(
                self, "Recognize Text",
                "All of the chosen pages already have text. Untick “Skip pages that "
                "already have text” to recognize them anyway.")
            return
        outcome = run_ocr(self, doc.ocr_source(), pages, v["language"])
        if isinstance(outcome, str):
            QMessageBox.warning(self, "Recognize Text", outcome)
            return
        if outcome.pages:
            self._run("Recognize text", lambda d: d.apply_ocr(outcome), structural=False)
        words = sum(outcome.words.values())
        done = f"{len(outcome.pages)} of {len(pages)} page(s)"
        msg = (f"Recognized {words} words on {done}." if outcome.pages
               else "No text was found on the chosen pages.")
        if outcome.cancelled:
            msg = "Stopped. " + msg
        self.statusBar().showMessage(msg, 10000)
        if self._search_term:
            self._run_search(self._search_term, keep_position=True)

    def apply_redactions(self) -> None:
        doc = self.session.document
        pending = sum(1 for p in range(doc.page_count)
                      for a in doc.annotations(p) if a.kind.value == "redact")
        if not pending:
            QMessageBox.information(self, "Redact",
                                    "No areas are marked. Use the Redact tool to mark them first.")
            return
        if QMessageBox.warning(
                self, "Apply redactions",
                f"Permanently remove all text, images and graphics under {pending} marked "
                "area(s)? You can undo this until you close the file, but once saved the "
                "content is gone from the PDF.",
                QMessageBox.Apply | QMessageBox.Cancel) == QMessageBox.Apply:
            self._run("Apply redactions", lambda d: d.apply_redactions(), structural=False)

    # ---- annotations & forms ---------------------------------------------------
    def _on_annot_selected(self, page: int, annot_id: int) -> None:
        has = annot_id >= 0
        self.act_delete.setEnabled(has)
        self.act_edit_annot.setEnabled(has)
        if has:
            self.comments.select(page, annot_id)

    def _edit_selected_annot(self) -> None:
        if self.view.selected_annot:
            self.view.edit_annotation(*self.view.selected_annot)

    def _goto_annotation(self, page: int, annot_id: int) -> None:
        self.tool_actions[Tool.SELECT].trigger()
        a = next((a for a in self.view.annots(page) if a.id == annot_id), None)
        if a is not None:
            self.view.ensure_rect_visible(page, a.rect)
            self.view._select_annot((page, annot_id))

    def _on_field_clicked(self, page: int, field_id: int) -> None:
        self.forms_dock.show()
        self.forms_dock.raise_()
        self.forms.focus_field(page, field_id)

    def _goto_field(self, page: int, field_id: int) -> None:
        f = next((f for f in self.view.fields(page) if f.id == field_id), None)
        if f is not None:
            self.view.ensure_rect_visible(page, f.rect)

    def _toggle_fields(self, on: bool) -> None:
        self.view.highlight_fields = on
        self.view.viewport().update()

    # ---- zoom & search ------------------------------------------------------------
    def _zoom_from_box(self, text: str) -> None:
        if text == "Fit Width":
            self.view.fit_width()
        elif text == "Fit Page":
            self.view.fit_page()
        else:
            try:
                self.view.set_zoom(float(text.strip().rstrip("%")) / 100)
            except ValueError:
                pass

    def _focus_search(self) -> None:
        self.search_box.setFocus()
        self.search_box.selectAll()

    def _search_cleared(self, text: str) -> None:
        if not text:
            self._clear_search()

    def _clear_search(self) -> None:
        self._search_term = ""
        self._hits, self._hit_order, self._hit_pos = {}, [], -1
        self.search_label.setText("")
        self.view.set_search_hits({}, None)

    def _search_enter(self) -> None:
        term = self.search_box.text().strip()
        if term and term == self._search_term:
            self.find_next()
        elif term:
            self._run_search(term)

    def _run_search(self, term: str, keep_position: bool = False) -> None:
        if self.session is None:
            return
        doc = self.session.document
        self._search_term = term
        self._hits = {}
        for p in range(doc.page_count):
            rects = doc.search(p, term)
            if rects:
                self._hits[p] = rects
        self._hit_order = [(p, i) for p in sorted(self._hits) for i in range(len(self._hits[p]))]
        if not self._hit_order:
            self._hit_pos = -1
            self.search_label.setText("No matches")
            self.view.set_search_hits({}, None)
            return
        if keep_position and 0 <= self._hit_pos < len(self._hit_order):
            self.view.set_search_hits(self._hits, None)
            self._show_hit(self._hit_pos, scroll=False)
            return
        start = self.view.current_page()
        self._hit_pos = next((n for n, (p, _) in enumerate(self._hit_order) if p >= start), 0)
        self._show_hit(self._hit_pos)

    def _show_hit(self, pos: int, scroll: bool = True) -> None:
        self._hit_pos = pos
        current = self._hit_order[pos]
        if scroll:
            self.view.set_search_hits(self._hits, current)
        else:
            self.view.current_hit = current
            self.view.viewport().update()
        self.search_label.setText(f"{pos + 1} of {len(self._hit_order)}")

    def find_next(self) -> None:
        if not self._hit_order:
            return self._search_enter() if self.search_box.text() else self._focus_search()
        self._show_hit((self._hit_pos + 1) % len(self._hit_order))

    def find_prev(self) -> None:
        if self._hit_order:
            self._show_hit((self._hit_pos - 1) % len(self._hit_order))

    # ---- misc -----------------------------------------------------------------
    def about(self) -> None:
        QMessageBox.about(self, "About Folio",
                          f"<h3>Folio {__version__}</h3>"
                          "<p>A free and open-source PDF editor.</p>"
                          "<p>PDF engine: MuPDF via PyMuPDF (AGPL-3.0).<br>"
                          "UI: Qt via PySide6 (LGPL-3.0).</p>")

    def dragEnterEvent(self, event) -> None:
        if any(u.toLocalFile().lower().endswith(".pdf") for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        pdfs = [u.toLocalFile() for u in event.mimeData().urls()
                if u.toLocalFile().lower().endswith(".pdf")]
        if len(pdfs) == 1:
            self.open_path(pdfs[0])
        elif len(pdfs) > 1:
            self.combine_dialog(pdfs)

    def closeEvent(self, event) -> None:
        if self._maybe_save():
            self.settings.setValue("geometry", self.saveGeometry())
            self._set_session(None)
            event.accept()
        else:
            event.ignore()
