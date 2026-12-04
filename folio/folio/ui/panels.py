"""Side panels: page thumbnails, comments list and form fields."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit,
    QListView, QListWidget, QListWidgetItem, QMenu, QScrollArea, QVBoxLayout,
    QWidget,
)

from folio.engine import AnnotKind, FieldType, FormField
from folio.ui.session import DocumentSession

THUMB_WIDTH = 120


class ThumbnailPanel(QListWidget):
    """Page thumbnails. Drag to reorder; right-click for page operations."""

    page_activated = Signal(int)
    page_moved = Signal(int, int)  # src, dst

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(QListView.IconMode)
        self.setFlow(QListView.TopToBottom)
        self.setWrapping(False)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Snap)
        self.setIconSize(QSize(THUMB_WIDTH, int(THUMB_WIDTH * 1.42)))
        self.setSpacing(6)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setMinimumWidth(THUMB_WIDTH + 40)
        self.setGridSize(QSize(THUMB_WIDTH + 24, int(THUMB_WIDTH * 1.42) + 30))
        self.setUniformItemSizes(False)
        self.setStyleSheet("QListWidget { background: #e6e7e9; }")
        self.context_actions: list = []
        self.session: DocumentSession | None = None
        self._pending: list[int] = []
        self._timer = QTimer(self, interval=0)
        self._timer.timeout.connect(self._render_some)
        self.currentRowChanged.connect(
            lambda r: self.page_activated.emit(r) if r >= 0 else None)

    def set_session(self, session: DocumentSession | None) -> None:
        if self.session is not None:
            self.session.changed.disconnect(self._on_changed)
        self.session = session
        if session is not None:
            session.changed.connect(self._on_changed)
        self.rebuild()

    def _on_changed(self, structural: bool) -> None:
        if structural:
            self.rebuild()
        else:
            self._queue_all()

    def rebuild(self) -> None:
        self.blockSignals(True)
        self.clear()
        if self.session is not None:
            doc = self.session.document
            for i in range(doc.page_count):
                w, h = doc.page_size(i)
                placeholder = QPixmap(THUMB_WIDTH, int(THUMB_WIDTH * h / w))
                placeholder.fill(Qt.white)
                item = QListWidgetItem(QIcon(placeholder), str(i + 1))
                item.setTextAlignment(Qt.AlignHCenter)
                item.setFlags(item.flags() | Qt.ItemIsDragEnabled)
                self.addItem(item)
        self.blockSignals(False)
        self._queue_all()

    def _queue_all(self) -> None:
        self._pending = list(range(self.count()))
        self._timer.start()

    def _render_some(self) -> None:
        if self.session is None or not self._pending:
            self._timer.stop()
            return
        doc = self.session.document
        for _ in range(4):  # a few per tick keeps the UI responsive
            if not self._pending:
                break
            i = self._pending.pop(0)
            if i >= doc.page_count or i >= self.count():
                continue
            w, _h = doc.page_size(i)
            r = doc.render(i, THUMB_WIDTH * self.devicePixelRatioF() / w)
            img = QImage(r.samples, r.width, r.height, r.stride, QImage.Format_RGB888).copy()
            painter = QPainter(img)
            painter.setPen(QColor(150, 150, 150))
            painter.drawRect(0, 0, img.width() - 1, img.height() - 1)
            painter.end()
            pix = QPixmap.fromImage(img)
            pix.setDevicePixelRatio(self.devicePixelRatioF())
            self.item(i).setIcon(QIcon(pix))

    def set_current_page(self, page: int) -> None:
        if 0 <= page < self.count() and self.currentRow() != page:
            self.blockSignals(True)
            self.setCurrentRow(page)
            self.blockSignals(False)
            self.scrollToItem(self.item(page))

    def selected_pages(self) -> list[int]:
        return sorted(self.row(i) for i in self.selectedItems())

    def dropEvent(self, event) -> None:
        # Don't let Qt rearrange items itself: report the move and let the
        # document change drive a rebuild, so view and file never disagree.
        if event.source() is not self:
            return event.ignore()
        src = self.currentRow()
        target = self.indexAt(event.position().toPoint())
        if target.isValid():
            dst = target.row()
            rect = self.visualRect(target)
            if event.position().y() > rect.center().y() and dst < src:
                dst += 1
            elif event.position().y() < rect.center().y() and dst > src:
                dst -= 1
        else:
            dst = self.count() - 1
        event.setDropAction(Qt.IgnoreAction)
        event.accept()
        if src >= 0 and dst != src:
            self.page_moved.emit(src, dst)

    def contextMenuEvent(self, event) -> None:
        if self.context_actions:
            menu = QMenu(self)
            for a in self.context_actions:
                menu.addSeparator() if a is None else menu.addAction(a)
            menu.exec(event.globalPos())


_KIND_LABELS = {
    AnnotKind.HIGHLIGHT: "Highlight", AnnotKind.UNDERLINE: "Underline",
    AnnotKind.STRIKEOUT: "Strikethrough", AnnotKind.NOTE: "Note",
    AnnotKind.FREETEXT: "Text box", AnnotKind.RECT: "Rectangle",
    AnnotKind.ELLIPSE: "Ellipse", AnnotKind.INK: "Drawing",
    AnnotKind.REDACT: "Redaction (pending)", AnnotKind.OTHER: "Annotation",
}


class CommentsPanel(QListWidget):
    """Every annotation in the document; click one to jump to it."""

    annotation_activated = Signal(int, int)  # page, annot id

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWordWrap(True)
        self.session: DocumentSession | None = None
        self.itemClicked.connect(self._clicked)

    def set_session(self, session: DocumentSession | None) -> None:
        if self.session is not None:
            self.session.changed.disconnect(self.rebuild)
        self.session = session
        if session is not None:
            session.changed.connect(self.rebuild)
        self.rebuild()

    def rebuild(self, *_):
        self.clear()
        if self.session is None:
            return
        doc = self.session.document
        for p in range(doc.page_count):
            for a in doc.annotations(p):
                label = f"p.{p + 1} · {_KIND_LABELS.get(a.kind, 'Annotation')}"
                if a.author:
                    label += f" · {a.author}"
                if a.contents:
                    label += f"\n{a.contents}"
                item = QListWidgetItem(label)
                item.setData(Qt.UserRole, (p, a.id))
                self.addItem(item)
        if self.count() == 0:
            item = QListWidgetItem("No comments or markup yet")
            item.setFlags(Qt.NoItemFlags)
            self.addItem(item)

    def _clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.UserRole)
        if data:
            self.annotation_activated.emit(*data)

    def select(self, page: int, annot_id: int) -> None:
        for i in range(self.count()):
            if self.item(i).data(Qt.UserRole) == (page, annot_id):
                self.blockSignals(True)
                self.setCurrentRow(i)
                self.blockSignals(False)
                return
        self.clearSelection()


class FormsPanel(QScrollArea):
    """Editors for every form field. Changes are committed as undoable edits."""

    field_activated = Signal(int, int)  # page, field id

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.session: DocumentSession | None = None
        self._editors: dict[tuple[int, int], QWidget] = {}
        self._signature: list[tuple] = []
        self._build_empty()

    def _build_empty(self, text: str = "This document has no form fields.") -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet("color: gray")
        lay.addWidget(label)
        lay.addStretch()
        self.setWidget(w)
        self._editors = {}
        self._signature = []

    def set_session(self, session: DocumentSession | None) -> None:
        if self.session is not None:
            self.session.changed.disconnect(self.rebuild)
        self.session = session
        if session is not None:
            session.changed.connect(self.rebuild)
        self._signature = []
        self.rebuild()

    def rebuild(self, *_):
        if self.session is None:
            return self._build_empty("No document open.")
        fields = self.session.document.form_fields()
        signature = [(f.page, f.id, f.type) for f in fields]
        if signature and signature == self._signature:
            self._sync_values(fields)  # same fields: update in place, keep focus
            return
        if not fields:
            return self._build_empty()
        self._signature = signature
        self._editors = {}
        w = QWidget()
        form = QFormLayout(w)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        last_page = None
        for f in fields:
            if f.page != last_page:
                header = QLabel(f"<b>Page {f.page + 1}</b>")
                form.addRow(header)
                last_page = f.page
            editor = self._make_editor(f)
            if editor is None:
                continue
            self._editors[(f.page, f.id)] = editor
            form.addRow(f.name or "(unnamed)", editor)
        self.setWidget(w)

    def _make_editor(self, f: FormField) -> QWidget | None:
        key = (f.page, f.id)
        if f.type == FieldType.TEXT:
            e = QLineEdit(str(f.value))
            e.editingFinished.connect(lambda e=e, f=f: self._commit(f, e.text()))
        elif f.type in (FieldType.CHECKBOX, FieldType.RADIO):
            e = QCheckBox(f.on_state if f.type == FieldType.RADIO else "")
            e.setChecked(bool(f.value))
            e.toggled.connect(lambda v, f=f: self._commit(f, v))
        elif f.type in (FieldType.COMBOBOX, FieldType.LISTBOX):
            e = QComboBox()
            e.addItems(f.options)
            e.setCurrentText(str(f.value))
            e.currentTextChanged.connect(lambda v, f=f: self._commit(f, v))
        elif f.type == FieldType.SIGNATURE:
            e = QLabel("Signature field (signing: planned)")
            e.setStyleSheet("color: gray")
            return e
        else:
            return None
        e.setEnabled(not f.read_only)
        e.installEventFilter(self)
        e.setProperty("field_key", key)
        return e

    def eventFilter(self, obj, event) -> bool:
        if event.type() == event.Type.FocusIn:
            key = obj.property("field_key")
            if key:
                self.field_activated.emit(*key)
        return False

    def _commit(self, f: FormField, value) -> None:
        current = next((x for x in self.session.document.form_fields(f.page) if x.id == f.id), None)
        if current is None or current.value == value:
            return
        self.session.apply(f"Fill “{f.name}”",
                           lambda d: d.set_field_value(f.page, f.id, value))

    def _sync_values(self, fields: list[FormField]) -> None:
        for f in fields:
            e = self._editors.get((f.page, f.id))
            if e is None or e.hasFocus():
                continue
            e.blockSignals(True)
            if isinstance(e, QLineEdit):
                e.setText(str(f.value))
            elif isinstance(e, QCheckBox):
                e.setChecked(bool(f.value))
            elif isinstance(e, QComboBox):
                e.setCurrentText(str(f.value))
            e.blockSignals(False)

    def focus_field(self, page: int, field_id: int) -> None:
        e = self._editors.get((page, field_id))
        if e is not None:
            self.ensureWidgetVisible(e)
            e.setFocus()
            if isinstance(e, QLineEdit):
                e.selectAll()
