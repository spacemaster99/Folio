"""PDF engine layer. The UI imports only from here."""

from .base import (  # noqa: F401
    Annotation, AnnotKind, Document, FieldType, FormField, PasswordRequired,
    Rect, RenderedPage, Word,
)
from .mupdf_backend import MuPDFDocument


def open_document(path: str, password: str | None = None) -> Document:
    return MuPDFDocument(path, password=password)


def new_document() -> Document:
    return MuPDFDocument.new()
