"""Entry point: `folio [file.pdf]` or `python -m folio [file.pdf]`."""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

RESOURCES = Path(__file__).resolve().parent / "resources"


def log_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    path = base / "Folio"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _install_excepthook() -> None:
    """Show unexpected errors instead of failing silently.

    A packaged Windows app has no console, so without this an error inside a
    button handler would vanish. It is logged and shown in a dialog instead.
    """
    def hook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        try:
            with open(log_dir() / "folio.log", "a", encoding="utf-8") as f:
                f.write(text + "\n")
        except OSError:
            pass
        if sys.stderr is not None:
            sys.stderr.write(text)
        from PySide6.QtWidgets import QApplication, QMessageBox
        if QApplication.instance() is not None:
            box = QMessageBox(QMessageBox.Critical, "Folio — unexpected error",
                              f"{exc_type.__name__}: {exc}\n\nYour document is still open; "
                              "save a copy if you can.")
            box.setDetailedText(text)
            box.exec()

    sys.excepthook = hook


def main(argv: list[str] | None = None) -> int:
    if sys.platform == "win32":
        # Give Folio its own taskbar identity (icon, pinning) instead of python.exe's.
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Folio.PDFEditor")
        except (AttributeError, OSError):
            pass

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from folio.ui.main_window import MainWindow

    _install_excepthook()
    argv = list(sys.argv if argv is None else argv)
    app = QApplication(argv)
    app.setApplicationName("Folio")
    app.setOrganizationName("Folio")
    icon = RESOURCES / ("folio.ico" if sys.platform == "win32" else "folio.png")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    win = MainWindow()
    win.show()
    files = [a for a in argv[1:] if not a.startswith("-")]
    if files:
        win.open_path(files[0])

    # Packaging check used by CI: start the real app, open the file, render a
    # page, write a report to the given path, and quit.
    report = os.environ.get("FOLIO_SMOKE_TEST")
    if report:
        from PySide6.QtCore import QTimer

        def finish():
            s = win.session
            pages = s.document.page_count if s else 0
            ok = s is not None and s.document.render(0, 1.0).width > 0
            # Check the bundled OCR language data loads and recognizes something.
            try:
                from folio.engine.ocr import recognize
                words = sum(recognize(s.document.ocr_source(), [0]).words.values())
            except Exception as exc:  # report, don't crash
                words, ok = f"error:{exc}", False
            ok = ok and isinstance(words, int) and words > 0
            Path(report).write_text(f"{'ok' if ok else 'fail'} pages={pages} ocr_words={words}\n")
            app.exit(0 if ok else 1)
        QTimer.singleShot(1500, finish)

    return app.exec()
