"""Engine-neutral document interface.

The UI talks only to these types, never to a PDF library directly. That keeps
the PDF backend swappable: the default backend uses PyMuPDF (AGPL), and a
permissively licensed backend (e.g. pypdfium2 + pikepdf) could be written
against the same interface if the project ever needs a non-copyleft license.

Coordinates are PDF points (1/72 inch) in DISPLAY space: the page as it is
shown, with its rotation already applied, origin at the top-left and y growing
downward. Backends convert to and from their own internal coordinates.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Sequence


@dataclass(frozen=True)
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    def normalized(self) -> "Rect":
        return Rect(min(self.x0, self.x1), min(self.y0, self.y1),
                    max(self.x0, self.x1), max(self.y0, self.y1))

    def intersects(self, other: "Rect") -> bool:
        a, b = self.normalized(), other.normalized()
        return a.x0 < b.x1 and b.x0 < a.x1 and a.y0 < b.y1 and b.y0 < a.y1

    def contains_point(self, x: float, y: float) -> bool:
        r = self.normalized()
        return r.x0 <= x <= r.x1 and r.y0 <= y <= r.y1


Color = tuple[float, float, float]  # RGB, each 0..1


class AnnotKind(str, Enum):
    HIGHLIGHT = "highlight"
    UNDERLINE = "underline"
    STRIKEOUT = "strikeout"
    NOTE = "note"            # sticky note (Text annotation)
    FREETEXT = "freetext"    # text box drawn on the page
    RECT = "rect"
    ELLIPSE = "ellipse"
    INK = "ink"              # freehand drawing
    REDACT = "redact"        # pending redaction (removed on apply)
    OTHER = "other"


@dataclass
class Annotation:
    id: int                  # stable within a page until the doc is reloaded
    page: int
    kind: AnnotKind
    rect: Rect
    contents: str = ""
    author: str = ""


class FieldType(str, Enum):
    TEXT = "text"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    COMBOBOX = "combobox"
    LISTBOX = "listbox"
    BUTTON = "button"
    SIGNATURE = "signature"
    UNKNOWN = "unknown"


@dataclass
class FormField:
    id: int                  # widget id, unique within its page
    page: int
    name: str
    type: FieldType
    value: str | bool
    rect: Rect
    options: list[str] = field(default_factory=list)
    on_state: str = ""       # export value for checkbox/radio when checked
    read_only: bool = False


@dataclass(frozen=True)
class Word:
    rect: Rect
    text: str
    block: int
    line: int


@dataclass(frozen=True)
class Link:
    rect: Rect
    uri: str = ""            # web address or file, for external links
    page: int = -1           # target page index, for links inside the document


class Position(str, Enum):
    TOP_LEFT = "top-left"
    TOP_CENTER = "top-center"
    TOP_RIGHT = "top-right"
    BOTTOM_LEFT = "bottom-left"
    BOTTOM_CENTER = "bottom-center"
    BOTTOM_RIGHT = "bottom-right"


# Permission names accepted by Document.protect()
PERMISSIONS = ("print", "copy", "modify", "annotate", "forms", "assemble")


@dataclass(frozen=True)
class RenderedPage:
    """An RGB888 bitmap of a rendered page."""
    width: int
    height: int
    stride: int
    samples: bytes


class PasswordRequired(Exception):
    """Raised when a document is encrypted and no/incorrect password is given."""


class Document(ABC):
    """An open, editable PDF document."""

    path: str | None

    # ---- lifecycle -------------------------------------------------------
    @abstractmethod
    def save(self, path: str | None = None) -> None:
        """Write the document. Defaults to the path it was opened from."""

    @abstractmethod
    def close(self) -> None: ...

    @property
    @abstractmethod
    def modified(self) -> bool: ...

    @abstractmethod
    def snapshot(self) -> bytes:
        """Serialize the full current state (used for undo/redo)."""

    @abstractmethod
    def restore(self, data: bytes) -> None:
        """Replace the current state with a previous snapshot."""

    # ---- pages -----------------------------------------------------------
    @property
    @abstractmethod
    def page_count(self) -> int: ...

    @abstractmethod
    def page_size(self, index: int) -> tuple[float, float]:
        """(width, height) in points, as displayed (rotation applied)."""

    @abstractmethod
    def page_rotation(self, index: int) -> int: ...

    @abstractmethod
    def render(self, index: int, zoom: float) -> RenderedPage: ...

    @abstractmethod
    def rotate_pages(self, indices: Sequence[int], degrees: int) -> None: ...

    @abstractmethod
    def delete_pages(self, indices: Sequence[int]) -> None: ...

    @abstractmethod
    def move_page(self, src: int, dst: int) -> None:
        """Move page `src` so that it ends up at index `dst`."""

    @abstractmethod
    def insert_blank_page(self, at: int, width: float = 612, height: float = 792) -> None: ...

    @abstractmethod
    def insert_pdf(self, path: str, at: int | None = None,
                   password: str | None = None) -> int:
        """Insert all pages of another PDF. Returns the number of pages added."""

    @abstractmethod
    def extract_pages(self, indices: Sequence[int], path: str) -> None:
        """Write the given pages to a new PDF file."""

    @abstractmethod
    def replace_pages(self, first: int, last: int, path: str,
                      src_first: int = 0, src_last: int | None = None,
                      password: str | None = None) -> int:
        """Replace pages first..last (inclusive) with pages from another PDF.

        Returns the number of pages inserted.
        """

    # ---- stamping ----------------------------------------------------------
    @abstractmethod
    def add_page_numbers(self, indices: Sequence[int], template: str = "{n}",
                         position: "Position" = None, start: int = 1,
                         fontsize: float = 10, margin: float = 28,
                         color: Color = (0, 0, 0)) -> None:
        """Stamp page numbers. `template` may use {n} and {total}."""

    @abstractmethod
    def add_watermark(self, indices: Sequence[int], text: str,
                      fontsize: float | None = None, angle: float = 45,
                      color: Color = (0.5, 0.5, 0.5), opacity: float = 0.25,
                      behind: bool = False) -> None:
        """Stamp text across the middle of pages. fontsize=None fits the page."""

    # ---- links ---------------------------------------------------------------
    @abstractmethod
    def links(self, index: int) -> list["Link"]: ...

    # ---- OCR -------------------------------------------------------------------
    @abstractmethod
    def has_text(self, index: int) -> bool:
        """True if the page already has (searchable) text."""

    @abstractmethod
    def ocr_source(self) -> bytes:
        """The current document as plain PDF bytes, for OCR in a background thread."""

    @abstractmethod
    def apply_ocr(self, result) -> int:
        """Lay recognized text over the pages. Returns the number of pages changed."""

    # ---- security --------------------------------------------------------------
    @abstractmethod
    def protection(self) -> str | None:
        """Description of the current encryption, or None if unprotected."""

    @abstractmethod
    def protect(self, open_password: str = "", owner_password: str = "",
                allow: Sequence[str] = ()) -> None:
        """Encrypt with AES-256.

        open_password: needed to open the file ("" = anyone can open it).
        owner_password: needed to change restrictions (defaults to open_password).
        allow: permission names from PERMISSIONS that stay allowed.
        """

    @abstractmethod
    def unprotect(self) -> None:
        """Remove encryption and restrictions."""

    # ---- text ------------------------------------------------------------
    @abstractmethod
    def words(self, index: int) -> list[Word]: ...

    @abstractmethod
    def search(self, index: int, needle: str) -> list[Rect]: ...

    # ---- annotations -----------------------------------------------------
    @abstractmethod
    def annotations(self, index: int) -> list[Annotation]: ...

    @abstractmethod
    def add_text_markup(self, index: int, kind: AnnotKind, rects: Sequence[Rect],
                        color: Color | None = None) -> int: ...

    @abstractmethod
    def add_note(self, index: int, x: float, y: float, text: str) -> int: ...

    @abstractmethod
    def add_freetext(self, index: int, rect: Rect, text: str,
                     fontsize: float = 12, color: Color = (0, 0, 0)) -> int: ...

    @abstractmethod
    def add_shape(self, index: int, kind: AnnotKind, rect: Rect,
                  color: Color = (1, 0, 0), width: float = 1.5) -> int: ...

    @abstractmethod
    def add_ink(self, index: int, strokes: Sequence[Sequence[tuple[float, float]]],
                color: Color = (0, 0, 1), width: float = 2) -> int: ...

    @abstractmethod
    def set_annotation_contents(self, index: int, annot_id: int, text: str) -> None: ...

    @abstractmethod
    def delete_annotation(self, index: int, annot_id: int) -> None: ...

    # ---- redaction & images ----------------------------------------------
    @abstractmethod
    def mark_redaction(self, index: int, rect: Rect) -> int: ...

    @abstractmethod
    def apply_redactions(self) -> int:
        """Permanently remove content under all redaction marks. Returns count."""

    @abstractmethod
    def insert_image(self, index: int, rect: Rect, image_path: str) -> None: ...

    # ---- forms -----------------------------------------------------------
    @abstractmethod
    def form_fields(self, index: int | None = None) -> list[FormField]: ...

    @abstractmethod
    def set_field_value(self, index: int, field_id: int, value: str | bool) -> None: ...

    # ---- metadata --------------------------------------------------------
    @abstractmethod
    def metadata(self) -> dict[str, str]: ...

    @abstractmethod
    def set_metadata(self, meta: dict[str, str]) -> None: ...
