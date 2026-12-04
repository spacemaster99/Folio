"""Runs OCR in a background thread with a progress window."""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QProgressDialog, QWidget

from folio.engine.ocr import OcrResult, recognize


class OcrThread(QThread):
    progressed = Signal(int, int)
    succeeded = Signal(object)    # OcrResult
    failed = Signal(str)

    def __init__(self, pdf: bytes, pages: list[int], language: str, parent=None):
        super().__init__(parent)
        self.pdf, self.pages, self.language = pdf, pages, language
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            result = recognize(self.pdf, self.pages, self.language,
                               progress=lambda d, t: self.progressed.emit(d, t),
                               cancelled=lambda: self._cancel)
        except Exception as exc:
            self.failed.emit(str(exc))
        else:
            self.succeeded.emit(result)


def run_ocr(parent: QWidget, pdf: bytes, pages: list[int], language: str) -> OcrResult | str:
    """Show a progress window while OCR runs. Returns the result or an error message.

    The window is modal, so the document can't change while OCR works on its copy.
    """
    dlg = QProgressDialog(f"Recognizing text on {len(pages)} page(s)…", "Stop", 0,
                          len(pages), parent)
    dlg.setWindowTitle("Recognize Text")
    dlg.setMinimumDuration(0)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    dlg.setValue(0)
    outcome: dict = {}
    thread = OcrThread(pdf, pages, language, parent)

    def progressed(done, total):
        dlg.setValue(done)
        dlg.setLabelText(f"Recognizing text… page {done} of {total} done")

    thread.progressed.connect(progressed)
    thread.succeeded.connect(lambda r: outcome.setdefault("result", r))
    thread.failed.connect(lambda m: outcome.setdefault("error", m))
    thread.finished.connect(dlg.accept)
    dlg.canceled.connect(thread.cancel)
    dlg.canceled.connect(lambda: dlg.setLabelText("Stopping after the current page…"))
    thread.start()
    if thread.isRunning():
        dlg.exec()
    thread.wait()
    dlg.deleteLater()
    thread.deleteLater()
    return outcome.get("result") or outcome.get("error", "OCR stopped unexpectedly.")
