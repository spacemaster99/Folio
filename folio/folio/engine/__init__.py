"""PDF engine layer. The UI imports only from here."""

from .base import (  # noqa: F401
    PERMISSIONS, Annotation, AnnotKind, Document, FieldType, FormField, Link,
    PasswordRequired, Position, Rect, RenderedPage, Word,
)
from .mupdf_backend import MuPDFDocument, pdf_page_count  # noqa: F401


def open_document(path: str, password: str | None = None) -> Document:
    return MuPDFDocument(path, password=password)


def new_document() -> Document:
    return MuPDFDocument.new()


def combine_files(paths: list[str], passwords: dict[str, str] | None = None) -> Document:
    """Make a new, unsaved document from several PDFs, in order."""
    return MuPDFDocument.combine(paths, passwords or {})
