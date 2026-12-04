"""PyMuPDF implementation of the Folio document interface.

PyMuPDF/MuPDF is licensed AGPL-3.0 (or commercially by Artifex). Using this
backend makes the distributed application AGPL as well.
"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
from typing import Sequence

import pymupdf

import math

from .base import (
    PERMISSIONS, Annotation, AnnotKind, Color, Document, FieldType, FormField,
    Link, PasswordRequired, Position, Rect, RenderedPage, Word,
)

_PERM_FLAGS = {
    "print": pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ,
    "copy": pymupdf.PDF_PERM_COPY,
    "modify": pymupdf.PDF_PERM_MODIFY,
    "annotate": pymupdf.PDF_PERM_ANNOTATE,
    "forms": pymupdf.PDF_PERM_FORM,
    "assemble": pymupdf.PDF_PERM_ASSEMBLE,
}


def _open_other(path: str, password: str | None) -> pymupdf.Document:
    """Open a second PDF (to insert/replace/combine), unlocking it if needed."""
    other = pymupdf.open(path)
    if other.needs_pass and not (password and other.authenticate(password)):
        other.close()
        raise PasswordRequired(path)
    return other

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


def pdf_page_count(path: str, password: str | None = None) -> int:
    other = _open_other(path, password)
    try:
        return other.page_count
    finally:
        other.close()


class MuPDFDocument(Document):
    def __init__(self, path: str | None = None, password: str | None = None,
                 data: bytes | None = None):
        self.path = path
        # Passwords known for this document. Kept so that undo/redo can reopen
        # snapshots taken before and after protection was added or changed.
        self._passwords: list[str] = [password] if password else []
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
        had_open_password = bool(self._doc.needs_pass)
        self._unlock()
        # Encryption to write on save. MuPDF decrypts documents in memory and
        # would save them unprotected, so Folio tracks this itself.
        self._security = self._detect_security(had_open_password)
        self._dirty = False
        self.author = os.environ.get("USER", "")

    @classmethod
    def new(cls) -> "MuPDFDocument":
        doc = cls()
        doc.insert_blank_page(0)
        doc._dirty = False
        return doc

    @classmethod
    def combine(cls, paths: Sequence[str], passwords: dict[str, str]) -> "MuPDFDocument":
        if not paths:
            raise ValueError("no files to combine")
        doc = cls()
        for path in paths:
            other = _open_other(path, passwords.get(path))
            try:
                doc._doc.insert_pdf(other)
            finally:
                other.close()
        doc._dirty = True
        return doc

    def _unlock(self) -> None:
        if not self._doc.needs_pass:
            return
        for pw in self._passwords:
            if self._doc.authenticate(pw):
                return
        raise PasswordRequired(self.path or "document")

    def _detect_security(self, had_open_password: bool) -> dict | None:
        if self._doc.xref_get_key(-1, "Encrypt")[0] == "null":
            return None
        kind, value = self._doc.xref_get_key(-1, "Encrypt/P")
        perms = int(value) if kind == "int" else -1
        user, owner = "", None
        for pw in self._passwords:
            result = self._doc.authenticate(pw)
            if result & 4:
                owner = pw
            if result & 2:
                user = pw
        if had_open_password and not user:
            # Opened with the owner password; the original open password can't
            # be recovered, so the owner password becomes the open password too.
            user = owner or ""
        # Unknown owner password: keep the file's restrictions by locking them
        # with a random owner password nobody knows (as before, effectively).
        return {"user": user, "owner": owner or secrets.token_hex(16),
                "perms": perms, "owner_known": owner is not None}

    def _encryption_args(self) -> dict:
        sec = self._security
        if sec is None:
            return {"encryption": pymupdf.PDF_ENCRYPT_NONE}
        return {"encryption": pymupdf.PDF_ENCRYPT_AES_256, "owner_pw": sec["owner"],
                "user_pw": sec["user"], "permissions": sec["perms"]}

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
            self._doc.save(tmp, garbage=3, deflate=True, **self._encryption_args())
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

    _SNAP_MAGIC = b"FOLIO-SNAPSHOT-1\n"

    def snapshot(self) -> bytes:
        # Unencrypted PDF bytes plus the protection settings, so undo/redo
        # also covers adding or removing a password.
        header = json.dumps(self._security).encode() + b"\n"
        return self._SNAP_MAGIC + header + self._doc.tobytes()

    def restore(self, data: bytes) -> None:
        if data.startswith(self._SNAP_MAGIC):
            header, _, pdf = data[len(self._SNAP_MAGIC):].partition(b"\n")
            security = json.loads(header)
        else:
            pdf, security = data, self._security
        old = self._doc
        self._doc = pymupdf.open("pdf", pdf)
        self._unlock()
        old.close()
        self._security = security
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

    def insert_pdf(self, path: str, at: int | None = None,
                   password: str | None = None) -> int:
        other = _open_other(path, password)
        try:
            count = other.page_count
            start = -1 if at is None or at >= self.page_count else at
            self._doc.insert_pdf(other, start_at=start)
        finally:
            other.close()
        self._touch()
        return count

    def replace_pages(self, first: int, last: int, path: str,
                      src_first: int = 0, src_last: int | None = None,
                      password: str | None = None) -> int:
        if not 0 <= first <= last < self.page_count:
            raise IndexError(f"pages {first + 1}-{last + 1} are not in this document")
        other = _open_other(path, password)
        try:
            if src_last is None:
                src_last = other.page_count - 1
            if not 0 <= src_first <= src_last < other.page_count:
                raise IndexError(f"the other file has pages 1-{other.page_count}")
            count = src_last - src_first + 1
            # Insert first, then delete, so the document never has zero pages.
            self._doc.insert_pdf(other, from_page=src_first, to_page=src_last,
                                 start_at=first)
        finally:
            other.close()
        self._doc.delete_pages(from_page=first + count, to_page=last + count)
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

    # ---- stamping ----------------------------------------------------------
    def _place_text(self, page: pymupdf.Page, text: str, x: float, y: float,
                    fontsize: float, color: Color, angle: float = 0,
                    opacity: float = 1, behind: bool = False) -> None:
        """Write text whose baseline starts at display point (x, y).

        The text reads upright on screen at `angle` degrees (counter-clockwise),
        whatever the page's own rotation is.
        """
        p = pymupdf.Point(x, y) * page.derotation_matrix
        page.insert_text(
            p, text, fontsize=fontsize, fontname="helv", color=color,
            rotate=page.rotation, fill_opacity=opacity, overlay=not behind,
            morph=(p, pymupdf.Matrix(angle)) if angle else None)

    def add_page_numbers(self, indices: Sequence[int], template: str = "{n}",
                         position: Position | None = None, start: int = 1,
                         fontsize: float = 10, margin: float = 28,
                         color: Color = (0, 0, 0)) -> None:
        position = Position(position or Position.BOTTOM_CENTER)
        idx = sorted(set(indices))
        total = start + len(idx) - 1
        for n, i in enumerate(idx, start=start):
            page = self._page(i)
            w, h = self.page_size(i)
            text = template.format(n=n, total=total)
            width = pymupdf.get_text_length(text, fontname="helv", fontsize=fontsize)
            col = position.value.split("-")[1]
            x = {"left": margin, "center": (w - width) / 2, "right": w - margin - width}[col]
            y = margin + fontsize * 0.8 if position.value.startswith("top") else h - margin
            self._place_text(page, text, x, y, fontsize, color)
        self._touch()

    def add_watermark(self, indices: Sequence[int], text: str,
                      fontsize: float | None = None, angle: float = 45,
                      color: Color = (0.5, 0.5, 0.5), opacity: float = 0.25,
                      behind: bool = False) -> None:
        if not text.strip():
            raise ValueError("watermark text is empty")
        rad = math.radians(angle)
        ux, uy = math.cos(rad), -math.sin(rad)      # reading direction on screen
        nx, ny = math.sin(rad), math.cos(rad)       # "down" relative to the text
        unit = pymupdf.get_text_length(text, fontname="helv", fontsize=1)
        for i in sorted(set(indices)):
            page = self._page(i)
            w, h = self.page_size(i)
            fs = fontsize
            if fs is None:  # as big as fits along the diagonal, with a margin
                limits = [w / abs(ux) if abs(ux) > 1e-6 else math.inf,
                          h / abs(uy) if abs(uy) > 1e-6 else math.inf]
                fs = max(8.0, min(200.0, 0.75 * min(limits) / unit))
            length = unit * fs
            cx, cy = w / 2, h / 2
            # Start of the baseline so the text's middle sits at the page centre.
            x = cx - ux * length / 2 + nx * fs * 0.35
            y = cy - uy * length / 2 + ny * fs * 0.35
            self._place_text(page, text, x, y, fs, color, angle, opacity, behind)
        self._touch()

    # ---- links ---------------------------------------------------------------
    def links(self, index: int) -> list[Link]:
        page = self._page(index)
        out = []
        for ln in page.get_links():
            rect = self._to_display(page, ln["from"])
            kind = ln.get("kind")
            if kind in (pymupdf.LINK_GOTO, pymupdf.LINK_NAMED) and ln.get("page", -1) >= 0:
                out.append(Link(rect, page=ln["page"]))
            elif kind == pymupdf.LINK_URI and ln.get("uri"):
                out.append(Link(rect, uri=ln["uri"]))
            elif kind in (pymupdf.LINK_LAUNCH, pymupdf.LINK_GOTOR) and ln.get("file"):
                out.append(Link(rect, uri=ln["file"]))
        return out

    # ---- OCR -------------------------------------------------------------------
    def has_text(self, index: int) -> bool:
        return bool(self._page(index).get_text("text").strip())

    def ocr_source(self) -> bytes:
        return self._doc.tobytes()

    def apply_ocr(self, result) -> int:
        count = 0
        for i, data in sorted(result.pages.items()):
            if not 0 <= i < self.page_count:
                continue
            page = self._page(i)
            with pymupdf.open("pdf", data) as overlay:
                # The overlay was made from the page as displayed, so place it on
                # the unrotated page area turned by the page's rotation.
                target = page.rect * page.derotation_matrix
                target.normalize()
                page.show_pdf_page(target, overlay, 0, rotate=page.rotation)
            count += 1
        if count:
            self._touch()
        return count

    # ---- security ------------------------------------------------------------
    def protection(self) -> str | None:
        sec = self._security
        if sec is None:
            return None
        parts = ["AES-256 encryption"]
        parts.append("password needed to open" if sec["user"] else "opens without a password")
        all_flags = 0
        for flag in _PERM_FLAGS.values():
            all_flags |= flag
        if sec["perms"] & all_flags != all_flags:
            blocked = [n for n, f in _PERM_FLAGS.items() if not sec["perms"] & f]
            parts.append("restricted: no " + ", ".join(blocked))
        return "; ".join(parts)

    def protect(self, open_password: str = "", owner_password: str = "",
                allow: Sequence[str] = ()) -> None:
        unknown = set(allow) - set(PERMISSIONS)
        if unknown:
            raise ValueError(f"unknown permissions: {', '.join(sorted(unknown))}")
        owner = owner_password or open_password
        if not owner:
            raise ValueError("set a password to open the file, a password for "
                             "restrictions, or both")
        perms = pymupdf.PDF_PERM_ACCESSIBILITY  # screen readers always allowed
        for name in allow:
            perms |= _PERM_FLAGS[name]
        self._security = {"user": open_password, "owner": owner, "perms": perms,
                          "owner_known": True}
        self._touch()

    def unprotect(self) -> None:
        self._security = None
        self._touch()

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
