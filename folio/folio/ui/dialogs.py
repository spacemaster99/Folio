"""Dialogs for page and document tools."""

from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDialog,
    QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QRadioButton, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from folio.engine import PERMISSIONS, Position

PDF_FILTER = "PDF documents (*.pdf);;All files (*)"


def _buttons(dialog: QDialog, ok_text: str = "OK") -> QDialogButtonBox:
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.button(QDialogButtonBox.Ok).setText(ok_text)
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    return box


class PageRangeWidget(QGroupBox):
    """All pages / selected pages / a range."""

    def __init__(self, page_count: int, selected: list[int], parent=None):
        super().__init__("Pages", parent)
        self.page_count = page_count
        self.selected = selected
        lay = QVBoxLayout(self)
        self.all = QRadioButton(f"All pages (1–{page_count})")
        self.sel = QRadioButton(self._selected_label())
        self.rng = QRadioButton("Pages")
        self.first = QSpinBox(minimum=1, maximum=page_count, value=1)
        self.last = QSpinBox(minimum=1, maximum=page_count, value=page_count)
        row = QHBoxLayout()
        row.addWidget(self.rng)
        row.addWidget(self.first)
        row.addWidget(QLabel("to"))
        row.addWidget(self.last)
        row.addStretch()
        lay.addWidget(self.all)
        lay.addWidget(self.sel)
        lay.addLayout(row)
        group = QButtonGroup(self)
        for b in (self.all, self.sel, self.rng):
            group.addButton(b)
        self.sel.setEnabled(len(selected) > 0 and len(selected) < page_count)
        self.all.setChecked(True)
        self.first.valueChanged.connect(lambda _v: self.rng.setChecked(True))
        self.last.valueChanged.connect(lambda _v: self.rng.setChecked(True))

    def _selected_label(self) -> str:
        if not self.selected:
            return "Selected pages"
        nums = ", ".join(str(i + 1) for i in self.selected[:8])
        more = "…" if len(self.selected) > 8 else ""
        return f"Selected pages ({nums}{more})"

    def pages(self) -> list[int]:
        if self.sel.isChecked():
            return list(self.selected)
        if self.rng.isChecked():
            a, b = sorted((self.first.value(), self.last.value()))
            return list(range(a - 1, b))
        return list(range(self.page_count))


# ---- Replace pages ------------------------------------------------------------

class ReplacePagesDialog(QDialog):
    """Replace a range of this document's pages with pages from another PDF."""

    def __init__(self, page_count: int, first: int, last: int, other_path: str,
                 other_count: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Replace Pages")
        form = QFormLayout(self)
        name = os.path.basename(other_path)
        form.addRow(QLabel(f"Replace pages in this document with pages from<br><b>{name}</b> "
                           f"({other_count} page{'s' if other_count != 1 else ''})."))
        self.first = QSpinBox(minimum=1, maximum=page_count, value=first + 1)
        self.last = QSpinBox(minimum=1, maximum=page_count, value=last + 1)
        self.src_first = QSpinBox(minimum=1, maximum=other_count, value=1)
        self.src_last = QSpinBox(minimum=1, maximum=other_count,
                                 value=min(other_count, max(1, last - first + 1)))
        form.addRow("Replace pages", self._pair(self.first, self.last, f"of {page_count}"))
        form.addRow("With pages", self._pair(self.src_first, self.src_last, f"of {other_count}"))
        self.summary = QLabel()
        self.summary.setStyleSheet("color: gray")
        form.addRow(self.summary)
        for w in (self.first, self.last, self.src_first, self.src_last):
            w.valueChanged.connect(self._update)
        self.buttons = _buttons(self, "Replace")
        form.addRow(self.buttons)
        self._update()

    @staticmethod
    def _pair(a: QSpinBox, b: QSpinBox, suffix: str) -> QWidget:
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(a)
        row.addWidget(QLabel("to"))
        row.addWidget(b)
        row.addWidget(QLabel(suffix))
        row.addStretch()
        return w

    def _update(self) -> None:
        ok = self.first.value() <= self.last.value() and self.src_first.value() <= self.src_last.value()
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(ok)
        if ok:
            n_out = self.last.value() - self.first.value() + 1
            n_in = self.src_last.value() - self.src_first.value() + 1
            self.summary.setText(f"{n_out} page{'s' if n_out != 1 else ''} will be removed and "
                                 f"{n_in} page{'s' if n_in != 1 else ''} inserted in their place.")
        else:
            self.summary.setText("The first page must not be after the last page.")

    def values(self) -> tuple[int, int, int, int]:
        """(first, last, src_first, src_last), zero-based and inclusive."""
        return (self.first.value() - 1, self.last.value() - 1,
                self.src_first.value() - 1, self.src_last.value() - 1)


# ---- Combine files ------------------------------------------------------------

class CombineDialog(QDialog):
    def __init__(self, start_dir: str = "", initial: list[str] | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Combine Files")
        self.resize(560, 420)
        self.start_dir = start_dir
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Files are combined from top to bottom. Drag to change the order."))
        row = QHBoxLayout()
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        row.addWidget(self.list, 1)
        side = QVBoxLayout()
        for text, slot in (("Add Files…", self.add_files), ("Remove", self.remove),
                           ("Move Up", lambda: self.move(-1)), ("Move Down", lambda: self.move(1))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            side.addWidget(b)
        side.addStretch()
        row.addLayout(side)
        lay.addLayout(row)
        self.buttons = _buttons(self, "Combine")
        lay.addWidget(self.buttons)
        self.list.model().rowsInserted.connect(self._update)
        self.list.model().rowsRemoved.connect(self._update)
        for p in initial or []:
            self._add(p)
        self._update()

    def _add(self, path: str) -> None:
        item = QListWidgetItem(os.path.basename(path))
        item.setToolTip(path)
        item.setData(Qt.UserRole, path)
        self.list.addItem(item)

    def add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Add PDF files", self.start_dir, PDF_FILTER)
        for p in paths:
            self._add(p)
        if paths:
            self.start_dir = os.path.dirname(paths[0])

    def remove(self) -> None:
        for item in self.list.selectedItems():
            self.list.takeItem(self.list.row(item))

    def move(self, delta: int) -> None:
        row = self.list.currentRow()
        new = row + delta
        if row < 0 or not 0 <= new < self.list.count():
            return
        item = self.list.takeItem(row)
        self.list.insertItem(new, item)
        self.list.setCurrentRow(new)

    def _update(self, *_) -> None:
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(self.list.count() >= 1)

    def paths(self) -> list[str]:
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]


# ---- Protect --------------------------------------------------------------------

_PERM_LABELS = {
    "print": "Printing",
    "copy": "Copying text and images",
    "modify": "Changing the document",
    "annotate": "Adding comments and markup",
    "forms": "Filling in forms",
    "assemble": "Inserting, deleting and rotating pages",
}


class ProtectDialog(QDialog):
    """Set or remove passwords and restrictions. Result: protect/unprotect/cancel."""

    REMOVE = 2

    def __init__(self, current: str | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Protect Document")
        self.resize(460, 0)
        lay = QVBoxLayout(self)
        status = QLabel(f"<b>Current protection:</b> {current or 'none'}")
        status.setWordWrap(True)
        lay.addWidget(status)

        self.open_box = QGroupBox("Require a password to open the document")
        self.open_box.setCheckable(True)
        self.open_box.setChecked(True)
        f = QFormLayout(self.open_box)
        self.open_pw = QLineEdit(echoMode=QLineEdit.Password)
        self.open_pw2 = QLineEdit(echoMode=QLineEdit.Password)
        f.addRow("Password", self.open_pw)
        f.addRow("Confirm", self.open_pw2)
        lay.addWidget(self.open_box)

        self.restrict_box = QGroupBox("Restrict what others can do")
        self.restrict_box.setCheckable(True)
        self.restrict_box.setChecked(False)
        f = QFormLayout(self.restrict_box)
        self.owner_pw = QLineEdit(echoMode=QLineEdit.Password)
        self.owner_pw2 = QLineEdit(echoMode=QLineEdit.Password)
        f.addRow("Permissions password", self.owner_pw)
        f.addRow("Confirm", self.owner_pw2)
        f.addRow(QLabel("Allow:"))
        self.perm_boxes = {}
        for name in PERMISSIONS:
            cb = QCheckBox(_PERM_LABELS[name])
            cb.setChecked(name in ("print", "forms"))
            self.perm_boxes[name] = cb
            f.addRow(cb)
        note = QLabel("Restrictions are honored by Acrobat and most PDF apps, but some "
                      "programs ignore them. Only the open password truly protects content.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray")
        f.addRow(note)
        lay.addWidget(self.restrict_box)

        self.error = QLabel()
        self.error.setStyleSheet("color: #c00")
        lay.addWidget(self.error)

        self.buttons = _buttons(self, "Apply")
        if current:
            remove = self.buttons.addButton("Remove Protection", QDialogButtonBox.DestructiveRole)
            remove.clicked.connect(lambda: self.done(self.REMOVE))
        lay.addWidget(self.buttons)
        for w in (self.open_pw, self.open_pw2, self.owner_pw, self.owner_pw2):
            w.textChanged.connect(self._validate)
        self.open_box.toggled.connect(self._validate)
        self.restrict_box.toggled.connect(self._validate)
        self._validate()

    def _validate(self, *_) -> None:
        msg = ""
        use_open, use_owner = self.open_box.isChecked(), self.restrict_box.isChecked()
        if not use_open and not use_owner:
            msg = "Choose at least one kind of protection."
        elif use_open and not self.open_pw.text():
            msg = "Enter a password to open the document."
        elif use_open and self.open_pw.text() != self.open_pw2.text():
            msg = "The open passwords don't match."
        elif use_owner and not self.owner_pw.text():
            msg = "Enter a permissions password."
        elif use_owner and self.owner_pw.text() != self.owner_pw2.text():
            msg = "The permissions passwords don't match."
        elif use_open and use_owner and self.open_pw.text() == self.owner_pw.text():
            msg = "Use a different permissions password, or anyone who can open the file can lift the restrictions."
        self.error.setText(msg)
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(not msg)

    def values(self) -> tuple[str, str, list[str]]:
        """(open_password, owner_password, allowed permissions)."""
        open_pw = self.open_pw.text() if self.open_box.isChecked() else ""
        if self.restrict_box.isChecked():
            allow = [n for n, cb in self.perm_boxes.items() if cb.isChecked()]
            return open_pw, self.owner_pw.text(), allow
        return open_pw, "", list(PERMISSIONS)


# ---- Page numbers -------------------------------------------------------------------

_POSITIONS = [
    (Position.BOTTOM_CENTER, "Bottom center"), (Position.BOTTOM_RIGHT, "Bottom right"),
    (Position.BOTTOM_LEFT, "Bottom left"), (Position.TOP_CENTER, "Top center"),
    (Position.TOP_RIGHT, "Top right"), (Position.TOP_LEFT, "Top left"),
]


class PageNumbersDialog(QDialog):
    def __init__(self, page_count: int, selected: list[int], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add Page Numbers")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.template = QComboBox(editable=True)
        self.template.addItems(["{n}", "Page {n}", "Page {n} of {total}", "{n} / {total}", "- {n} -"])
        self.template.setCurrentIndex(2)
        self.position = QComboBox()
        for value, label in _POSITIONS:
            self.position.addItem(label, value)
        self.start = QSpinBox(minimum=0, maximum=99999, value=1)
        self.size = QDoubleSpinBox(minimum=4, maximum=72, value=10, suffix=" pt")
        self.margin = QDoubleSpinBox(minimum=0, maximum=144, value=28, suffix=" pt")
        form.addRow("Format", self.template)
        form.addRow("", QLabel("<small>{n} = page number, {total} = last number</small>"))
        form.addRow("Position", self.position)
        form.addRow("Start at", self.start)
        form.addRow("Font size", self.size)
        form.addRow("Distance from edge", self.margin)
        self.preview = QLabel()
        self.preview.setStyleSheet("color: gray")
        form.addRow("Example", self.preview)
        lay.addLayout(form)
        self.range = PageRangeWidget(page_count, selected)
        lay.addWidget(self.range)
        note = QLabel("Numbers become part of the pages. Undo removes them until you close the file.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray")
        lay.addWidget(note)
        self.buttons = _buttons(self, "Add")
        lay.addWidget(self.buttons)
        self.template.editTextChanged.connect(self._preview)
        self.start.valueChanged.connect(self._preview)
        for b in (self.range.all, self.range.sel, self.range.rng):
            b.toggled.connect(self._preview)
        self.range.first.valueChanged.connect(self._preview)
        self.range.last.valueChanged.connect(self._preview)
        self._preview()

    def _preview(self, *_) -> None:
        try:
            pages = self.range.pages()
            total = self.start.value() + len(pages) - 1
            text = self.template.currentText().format(n=self.start.value(), total=total)
            ok = bool(text.strip()) and bool(pages)
        except (KeyError, IndexError, ValueError):
            text, ok = "Use only {n} and {total} in braces", False
        self.preview.setText(text)
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(ok)

    def values(self) -> dict:
        return dict(indices=self.range.pages(), template=self.template.currentText(),
                    position=self.position.currentData(), start=self.start.value(),
                    fontsize=self.size.value(), margin=self.margin.value())


# ---- Watermark ----------------------------------------------------------------------

class WatermarkDialog(QDialog):
    def __init__(self, page_count: int, selected: list[int], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add Watermark")
        self.color = QColor(128, 128, 128)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.text = QComboBox(editable=True)
        self.text.addItems(["CONFIDENTIAL", "DRAFT", "COPY", "SAMPLE", "DO NOT COPY"])
        self.auto_size = QCheckBox("Fit to page")
        self.auto_size.setChecked(True)
        self.size = QDoubleSpinBox(minimum=6, maximum=300, value=72, suffix=" pt")
        self.size.setEnabled(False)
        self.auto_size.toggled.connect(lambda on: self.size.setEnabled(not on))
        size_row = QWidget()
        r = QHBoxLayout(size_row)
        r.setContentsMargins(0, 0, 0, 0)
        r.addWidget(self.auto_size)
        r.addWidget(self.size)
        r.addStretch()
        self.angle = QSpinBox(minimum=-90, maximum=90, value=45, suffix="°")
        self.color_btn = QPushButton()
        self.color_btn.clicked.connect(self._pick_color)
        self._paint_color()
        self.opacity = QSlider(Qt.Horizontal, minimum=5, maximum=100, value=25)
        self.opacity_label = QLabel()
        self.opacity.valueChanged.connect(lambda v: self.opacity_label.setText(f"{v}%"))
        self.opacity_label.setText("25%")
        op_row = QWidget()
        r = QHBoxLayout(op_row)
        r.setContentsMargins(0, 0, 0, 0)
        r.addWidget(self.opacity)
        r.addWidget(self.opacity_label)
        self.behind = QCheckBox("Place behind page content")
        form.addRow("Text", self.text)
        form.addRow("Size", size_row)
        form.addRow("Angle", self.angle)
        form.addRow("Color", self.color_btn)
        form.addRow("Opacity", op_row)
        form.addRow("", self.behind)
        lay.addLayout(form)
        self.range = PageRangeWidget(page_count, selected)
        lay.addWidget(self.range)
        self.buttons = _buttons(self, "Add")
        lay.addWidget(self.buttons)
        self.text.editTextChanged.connect(
            lambda t: self.buttons.button(QDialogButtonBox.Ok).setEnabled(bool(t.strip())))

    def _pick_color(self) -> None:
        c = QColorDialog.getColor(self.color, self, "Watermark color")
        if c.isValid():
            self.color = c
            self._paint_color()

    def _paint_color(self) -> None:
        self.color_btn.setText(self.color.name())
        self.color_btn.setStyleSheet(
            f"background: {self.color.name()}; color: {'white' if self.color.lightness() < 128 else 'black'}")

    def values(self) -> dict:
        return dict(indices=self.range.pages(), text=self.text.currentText(),
                    fontsize=None if self.auto_size.isChecked() else self.size.value(),
                    angle=self.angle.value(), color=self.color.getRgbF()[:3],
                    opacity=self.opacity.value() / 100, behind=self.behind.isChecked())


# ---- OCR ------------------------------------------------------------------------------

class OcrDialog(QDialog):
    """Choose pages and language for text recognition."""

    def __init__(self, page_count: int, selected: list[int], languages: dict[str, str],
                 last_language: str = "eng", parent=None):
        """languages: code → display name of the installed languages."""
        super().__init__(parent)
        from folio.engine.ocr import LANGUAGE_DOWNLOAD_URL, user_tessdata_dir
        self.setWindowTitle("Recognize Text (OCR)")
        lay = QVBoxLayout(self)
        intro = QLabel("Makes scanned pages searchable and lets you select and copy their "
                       "text. The pages look exactly the same; an invisible text layer is "
                       "added on top.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.language = QComboBox()
        for code, name in sorted(languages.items(), key=lambda kv: kv[1]):
            self.language.addItem(f"{name} ({code})" if name != code else code, code)
        idx = self.language.findData(last_language)
        self.language.setCurrentIndex(max(idx, 0))
        self.second = QComboBox()
        self.second.addItem("(none)", "")
        for i in range(self.language.count()):
            self.second.addItem(self.language.itemText(i), self.language.itemData(i))
        form.addRow("Language", self.language)
        form.addRow("Also recognize", self.second)
        lay.addLayout(form)
        more = QLabel(f'<small>Need another language? Download its <i>.traineddata</i> file from '
                      f'<a href="{LANGUAGE_DOWNLOAD_URL}">tessdata_fast</a> into your '
                      f'languages folder, then reopen this window.</small>')
        more.setOpenExternalLinks(True)
        more.setWordWrap(True)
        lay.addWidget(more)
        folder = QPushButton("Open Languages Folder")
        self.languages_dir = user_tessdata_dir()

        def open_folder():
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            self.languages_dir.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.languages_dir)))
        folder.clicked.connect(open_folder)
        row = QHBoxLayout()
        row.addWidget(folder)
        row.addStretch()
        lay.addLayout(row)
        self.range = PageRangeWidget(page_count, selected)
        lay.addWidget(self.range)
        self.skip_text = QCheckBox("Skip pages that already have text")
        self.skip_text.setChecked(True)
        self.skip_text.setToolTip("Recognizing a page that already has text would add a "
                                  "second copy of that text.")
        lay.addWidget(self.skip_text)
        self.buttons = _buttons(self, "Recognize")
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(self.language.count() > 0)
        lay.addWidget(self.buttons)

    def values(self) -> dict:
        lang = self.language.currentData() or ""
        extra = self.second.currentData()
        if extra and extra != lang:
            lang = f"{lang}+{extra}"
        return dict(pages=self.range.pages(), language=lang,
                    skip_text=self.skip_text.isChecked())
