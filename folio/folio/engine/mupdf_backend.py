"""PyMuPDF implementation of the Folio document interface.

PyMuPDF/MuPDF is licensed AGPL-3.0 (or commercially by Artifex). Using this
backend makes the distributed application AGPL as well.
"""

from __future__ import annotations

import os
import tempfile
from typing import Sequence

import pymupdf

from .base import (
    Annotation, AnnotKind, Color, Document, FieldType, FormField,
    PasswordRequired, Rect, RenderedPage, Word,
)

_ANNOT_KINDS = {
    "Highlight": AnnotKind.HIGHLIGHT,
    "Underline": AnnotKind.UNDERLINE,
    "StrikeOut": AnnotKind.STRIKEOUT,
    "Text": AnnotKind.NOTE,
    "FreeText": AnnotKind.FREETEXT,
    "Square": AnnotKind.RECT,
    "Circle": AnnotKind.ELLIPSE,
    "Ink": AnnotKind.INK,
    "Redact": AnnotKind.REDACT,
}

_FIELD_TYPES = {
    pymupdf.PDF_WIDGET_TYPE_TEXT: FieldType.TEXT,
    pymupdf.PDF_WIDGET_TYPE_CHECKBOX: FieldType.CHECKBOX,
    pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON: FieldType.RADIO,
    pymupdf.PDF_WIDGET_TYPE_COMBOBOX: FieldType.COMBOBOX,
    pymupdf.PDF_WIDGET_TYPE_LISTBOX: FieldType.LISTBOX,
    pymupdf.PDF_WIDGET_TYPE_BUTTON: FieldType.BUTTON,
    pymupdf.PDF_WIDGET_TYPE_SIGNATURE: FieldType.SIGNATURE,
}

_DEFAULT_MARKUP_COLORS: dict[AnnotKind, Color] = {
    AnnotKind.HIGHLIGHT: (1.0, 0.92, 0.23),
    AnnotKind.UNDERLINE: (0.1, 0.4, 0.9),
    AnnotKind.STRIKEOUT: (0.85, 0.1, 0.1),
}


class MuPDFDocument(Document):
    def __init__(self, path: str | None = None, password: str | None = None,
                 data: bytes | None = None):
        self.path = path
        self._password = password
        if data is None and path is not None:
            # Read the file into memory instead of letting MuPDF keep it open.
            # On Windows an open file can't be replaced, so "Save" over the
            # original would fail with "Access is denied".
            with open(path, "rb") as f:
                data = f.read()
        if data is not None:
            self._doc = pymupdf.open("pdf", data)
        else:
            self._doc = pymupdf.open()
        self._unlock()
        self._dirty = False
        self.author = os.environ.get("USER", "")

    @classmethod
    def new(cls) -> "MuPDFDocument":
        doc = cls()
        doc.insert_blank_page(0)
        doc._dirty = False
        return doc

    def _unlock(self) -> None:
        if self._doc.needs_pass:
            if not self._password or not self._doc.authenticate(self._password):
                raise PasswordRequired(self.path or "document")

    # ---- coordinate helpers ---------------------------------------------
    def _page(self, index: int) -> pymupdf.Page:
        if not 0 <= index < self._doc.page_count:
            raise IndexError(f"page {index} out of range")
        return self._doc[index]

    @staticmethod
    def _to_display(page: pymupdf.Page, r: pymupdf.Rect) -> Rect:
        d = pymupdf.Rect(r) * page.rotation_matrix
        d.normalize()
        return Rect(d.x0, d.y0, d.x1, d.y1)

    @staticmethod
    def _to_page(page: pymupdf.Page, r: Rect) -> pymupdf.Rect:
        n = r.normalized()
        p = pymupdf.Rect(n.x0, n.y0, n.x1, n.y1) * page.derotation_matrix
        p.normalize()
        return p

    @staticmethod
    def _point_to_page(page: pymupdf.Page, x: float, y: float) -> pymupdf.Point:
        return pymupdf.Point(x, y) * page.derotation_matrix

    def _touch(self) -> None:
        self._dirty = True

    # ---- lifecycle -------------------------------------------------------
    def save(self, path: str | None = None) -> None:
        target = path or self.path
        if not target:
            raise ValueError("no path to save to")
        target = os.path.abspath(target)
        # Write to a temp file in the same folder, then swap it in. This works
        # even when overwriting the file the document was opened from, and a
        # crash mid-save never leaves a half-written PDF behind.
        fd, tmp = tempfile.mkstemp(suffix=".pdf", dir=os.path.dirname(target))
        os.close(fd)
        try:
            self._doc.save(tmp, garbage=3, deflate=True)
            os.replace(tmp, target)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        self.path = target
        self._dirty = False

    def close(self) -> None:
        self._doc.close()

    @property
    def modified(self) -> bool:
        return self._dirty

    def snapshot(self) -> bytes:
        return self._doc.tobytes()

    def restore(self, data: bytes) -> None:
        old = self._doc
        self._doc = pymupdf.open("pdf", data)
        self._unlock()
        old.close()
        self._touch()

    # ---- pages -----------------------------------------------------------
    @property
    def page_count(self) -> int:
        return self._doc.page_count

    def page_size(self, index: int) -> tuple[float, float]:
        r = self._page(index).rect
        return r.width, r.height

    def page_rotation(self, index: int) -> int:
        return self._page(index).rotation

    def render(self, index: int, zoom: float) -> RenderedPage:
        pix = self._page(index).get_pixmap(
            matrix=pymupdf.Matrix(zoom, zoom), alpha=False, annots=True)
        return RenderedPage(pix.width, pix.height, pix.stride, bytes(pix.samples))

    def rotate_pages(self, indices: Sequence[int], degrees: int) -> None:
        if degrees % 90:
            raise ValueError("rotation must be a multiple of 90")
        for i in indices:
            page = self._page(i)
            page.set_rotation((page.rotation + degrees) % 360)
        self._touch()

    def delete_pages(self, indices: Sequence[int]) -> None:
        idx = sorted(set(indices))
        if len(idx) >= self.page_count:
            raise ValueError("a PDF must keep at least one page")
        for i in idx:
            self._page(i)  # range check
        self._doc.delete_pages(idx)
        self._touch()

    def move_page(self, src: int, dst: int) -> None:
        n = self.page_count
        if not (0 <= src < n and 0 <= dst < n):
            raise IndexError("page index out of range")
        if src == dst:
            return
        # PyMuPDF's `to` means "insert in front of this page" (-1 = append).
        if dst > src:
            to = dst + 1 if dst + 1 < n else -1
        else:
            to = dst
        self._doc.move_page(src, to)
        self._touch()

    def insert_blank_page(self, at: int, width: float = 612, height: float = 792) -> None:
        self._doc.new_page(pno=at if at < self.page_count else -1,
                           width=width, height=height)
        self._touch()

    def insert_pdf(self, path: str, at: int | None = None) -> int:
        with pymupdf.open(path) as other:
            count = other.page_count
            start = -1 if at is None or at >= self.page_count else at
            self._doc.insert_pdf(other, start_at=start)
        self._touch()
        return count

    def extract_pages(self, indices: Sequence[int], path: str) -> None:
        out = pymupdf.open()
        try:
            for i in indices:
                self._page(i)
                out.insert_pdf(self._doc, from_page=i, to_page=i)
            out.save(path, garbage=3, deflate=True)
        finally:
            out.close()

    # ---- text ------------------------------------------------------------
    def words(self, index: int) -> list[Word]:
        page = self._page(index)
        return [
            Word(self._to_display(page, pymupdf.Rect(w[:4])), w[4], w[5], w[6])
            for w in page.get_text("words", sort=True)
        ]

    def search(self, index: int, needle: str) -> list[Rect]:
        page = self._page(index)
        return [self._to_display(page, r) for r in page.search_for(needle)]

    # ---- annotations -----------------------------------------------------
    def annotations(self, index: int) -> list[Annotation]:
        page = self._page(index)
        out = []
        for a in page.annots():
            out.append(Annotation(
                id=a.xref,
                page=index,
                kind=_ANNOT_KINDS.get(a.type[1], AnnotKind.OTHER),
                rect=self._to_display(page, a.rect),
                contents=a.info.get("content", ""),
                author=a.info.get("title", ""),
            ))
        return out

    def _finish(self, annot: pymupdf.Annot, contents: str | None = None) -> int:
        info = {"title": self.author}
        if contents is not None:
            info["content"] = contents
        annot.set_info(info)
        annot.update()
        self._touch()
        return annot.xref

    def add_text_markup(self, index: int, kind: AnnotKind, rects: Sequence[Rect],
                        color: Color | None = None) -> int:
        page = self._page(index)
        prects = [self._to_page(page, r) for r in rects]
        if not prects:
            raise ValueError("no text selected")
        adders = {
            AnnotKind.HIGHLIGHT: page.add_highlight_annot,
            AnnotKind.UNDERLINE: page.add_underline_annot,
            AnnotKind.STRIKEOUT: page.add_strikeout_annot,
        }
        if kind not in adders:
            raise ValueError(f"{kind} is not a text markup")
        annot = adders[kind](prects)
        annot.set_colors(stroke=color or _DEFAULT_MARKUP_COLORS[kind])
        return self._finish(annot)

    def add_note(self, index: int, x: float, y: float, text: str) -> int:
        page = self._page(index)
        annot = page.add_text_annot(self._point_to_page(page, x, y), text)
        return self._finish(annot, text)

    def add_freetext(self, index: int, rect: Rect, text: str,
                     fontsize: float = 12, color: Color = (0, 0, 0)) -> int:
        page = self._page(index)
        annot = page.add_freetext_annot(
            self._to_page(page, rect), text, fontsize=fontsize,
            text_color=color, rotate=page.rotation)
        return self._finish(annot, text)

    def add_shape(self, index: int, kind: AnnotKind, rect: Rect,
                  color: Color = (1, 0, 0), width: float = 1.5) -> int:
        page = self._page(index)
        prect = self._to_page(page, rect)
        if kind == AnnotKind.RECT:
            annot = page.add_rect_annot(prect)
        elif kind == AnnotKind.ELLIPSE:
            annot = page.add_circle_annot(prect)
        else:
            raise ValueError(f"{kind} is not a shape")
        annot.set_colors(stroke=color)
        annot.set_border(width=width)
        return self._finish(annot)

    def add_ink(self, index: int, strokes: Sequence[Sequence[tuple[float, float]]],
                color: Color = (0, 0, 1), width: float = 2) -> int:
        page = self._page(index)
        pstrokes = [[tuple(self._point_to_page(page, x, y)) for x, y in s]
                    for s in strokes if len(s) >= 2]
        if not pstrokes:
            raise ValueError("empty drawing")
        annot = page.add_ink_annot(pstrokes)
        annot.set_colors(stroke=color)
        annot.set_border(width=width)
        return self._finish(annot)

    def _annot(self, index: int, annot_id: int) -> tuple[pymupdf.Page, pymupdf.Annot]:
        page = self._page(index)
        for a in page.annots():
            if a.xref == annot_id:
                return page, a
        raise KeyError(f"annotation {annot_id} not found on page {index}")

    def set_annotation_contents(self, index: int, annot_id: int, text: str) -> None:
        _, a = self._annot(index, annot_id)
        a.set_info(content=text)
        a.update()  # regenerates the appearance (matters for FreeText)
        self._touch()

    def delete_annotation(self, index: int, annot_id: int) -> None:
        page, a = self._annot(index, annot_id)
        page.delete_annot(a)
        self._touch()

    # ---- redaction & images ----------------------------------------------
    def mark_redaction(self, index: int, rect: Rect) -> int:
        page = self._page(index)
        annot = page.add_redact_annot(self._to_page(page, rect), fill=(0, 0, 0))
        return self._finish(annot)

    def apply_redactions(self) -> int:
        count = 0
        for page in self._doc:
            n = sum(1 for a in page.annots() if a.type[1] == "Redact")
            if n:
                page.apply_redactions()
                count += n
        if count:
            self._touch()
        return count

    def insert_image(self, index: int, rect: Rect, image_path: str) -> None:
        page = self._page(index)
        page.insert_image(self._to_page(page, rect), filename=image_path,
                          rotate=page.rotation)
        self._touch()

    # ---- forms -----------------------------------------------------------
    def form_fields(self, index: int | None = None) -> list[FormField]:
        pages = range(self.page_count) if index is None else [index]
        out: list[FormField] = []
        for i in pages:
            page = self._page(i)
            for w in page.widgets():
                ftype = _FIELD_TYPES.get(w.field_type, FieldType.UNKNOWN)
                value: str | bool = w.field_value
                on_state = ""
                if ftype in (FieldType.CHECKBOX, FieldType.RADIO):
                    on_state = str(w.on_state())
                    value = bool(value) and value not in ("Off", False)
                out.append(FormField(
                    id=w.xref, page=i, name=w.field_name or "",
                    type=ftype,
                    value=value if value is not None else "",
                    rect=self._to_display(page, w.rect),
                    options=list(w.choice_values or []),
                    on_state=on_state,
                    read_only=bool(w.field_flags & 1),
                ))
        return out

    def set_field_value(self, index: int, field_id: int, value: str | bool) -> None:
        page = self._page(index)
        for w in page.widgets():
            if w.xref == field_id:
                if w.field_flags & 1:
                    raise PermissionError(f"field {w.field_name!r} is read-only")
                if w.field_type in (pymupdf.PDF_WIDGET_TYPE_CHECKBOX,
                                    pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON):
                    w.field_value = w.on_state() if value else "Off"
                else:
                    w.field_value = str(value)
                w.update()
                self._touch()
                return
        raise KeyError(f"field {field_id} not found on page {index}")

    # ---- metadata --------------------------------------------------------
    def metadata(self) -> dict[str, str]:
        return {k: v or "" for k, v in (self._doc.metadata or {}).items()
                if k in ("title", "author", "subject", "keywords", "creator", "producer")}

    def set_metadata(self, meta: dict[str, str]) -> None:
        current = dict(self._doc.metadata or {})
        current.update(meta)
        self._doc.set_metadata(current)
        self._touch()
