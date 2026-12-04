"""An open document plus its undo history.

Every edit goes through `DocumentSession.apply`, which snapshots the document
before and after the change and pushes an undo command. Whole-document
snapshots are simple and always correct; they cost memory proportional to file
size, so a later optimization is per-operation inverse commands for the common
cases (annotations, field values) and snapshots only for structural changes.
"""

from __future__ import annotations

from typing import Callable, TypeVar

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QUndoCommand, QUndoStack

from folio.engine import Document

T = TypeVar("T")

MAX_UNDO = 50


class _SnapshotCommand(QUndoCommand):
    def __init__(self, session: "DocumentSession", text: str,
                 before: bytes, after: bytes, structural: bool):
        super().__init__(text)
        self._session = session
        self._before = before
        self._after = after
        self._structural = structural
        self._first = True

    def redo(self) -> None:
        if self._first:          # the change was already applied by `apply`
            self._first = False
            return
        self._session._restore(self._after, self._structural)

    def undo(self) -> None:
        self._session._restore(self._before, self._structural)


class DocumentSession(QObject):
    # Emitted after any change. `structural` is True when pages were added,
    # removed, reordered or resized, so the views must rebuild their layout.
    changed = Signal(bool)
    dirty_changed = Signal(bool)

    def __init__(self, document: Document, parent: QObject | None = None):
        super().__init__(parent)
        self.document = document
        self.undo_stack = QUndoStack(self)
        self.undo_stack.setUndoLimit(MAX_UNDO)
        self.undo_stack.cleanChanged.connect(lambda clean: self.dirty_changed.emit(not clean))

    @property
    def path(self) -> str | None:
        return self.document.path

    @property
    def dirty(self) -> bool:
        return not self.undo_stack.isClean()

    def apply(self, text: str, fn: Callable[[Document], T], structural: bool = False) -> T:
        """Run an edit as one undoable step and return its result."""
        before = self.document.snapshot()
        try:
            result = fn(self.document)
        except Exception:
            # Roll back any partial change so the document stays consistent.
            self.document.restore(before)
            self.changed.emit(True)
            raise
        after = self.document.snapshot()
        self.undo_stack.push(_SnapshotCommand(self, text, before, after, structural))
        self.changed.emit(structural)
        return result

    def _restore(self, data: bytes, structural: bool) -> None:
        self.document.restore(data)
        self.changed.emit(structural)

    def save(self, path: str | None = None) -> None:
        self.document.save(path)
        self.undo_stack.setClean()

    def close(self) -> None:
        self.document.close()
