"""Printing.

Each page is rendered at the printer's resolution (capped at 300 dpi) and
scaled to fit the printable area. A page whose orientation differs from the
paper's (a landscape page on portrait paper, or the reverse) is turned 90° so
it fills the sheet instead of printing small, like Acrobat's "Auto
portrait/landscape".
"""

from __future__ import annotations

from typing import Sequence

from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPageLayout, QPainter, QTransform
from PySide6.QtPrintSupport import QPrinter

from folio.engine import Document

MAX_PRINT_DPI = 300


def suggested_orientation(doc: Document, pages: Sequence[int]) -> QPageLayout.Orientation:
    """Landscape if most of the pages are landscape."""
    landscape = sum(1 for i in pages if doc.page_size(i)[0] > doc.page_size(i)[1])
    return QPageLayout.Landscape if landscape * 2 > len(pages) else QPageLayout.Portrait


def print_pages(doc: Document, printer: QPrinter, pages: Sequence[int],
                auto_rotate: bool = True) -> None:
    dpi = min(printer.resolution(), MAX_PRINT_DPI)
    painter = QPainter()
    if not painter.begin(printer):
        raise RuntimeError("Could not start printing (is the printer available?)")
    try:
        for n, i in enumerate(pages):
            if n:
                printer.newPage()
            r = doc.render(i, dpi / 72)
            img = QImage(r.samples, r.width, r.height, r.stride, QImage.Format_RGB888)
            target = QRectF(painter.viewport())
            page_landscape = img.width() > img.height()
            paper_landscape = target.width() > target.height()
            if auto_rotate and page_landscape != paper_landscape and img.width() != img.height():
                # Turn it counter-clockwise (top of the page to the left edge), as
                # Windows does for landscape printing.
                img = img.transformed(QTransform().rotate(-90))
            scale = min(target.width() / img.width(), target.height() / img.height())
            w, h = img.width() * scale, img.height() * scale
            painter.drawImage(
                QRectF((target.width() - w) / 2, (target.height() - h) / 2, w, h), img)
    finally:
        painter.end()
