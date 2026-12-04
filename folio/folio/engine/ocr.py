"""Text recognition (OCR) for scanned pages.

How it works
------------
1. Each page is rendered as it is displayed (rotation applied) at OCR_DPI.
2. MuPDF's built-in Tesseract turns the image into a one-page PDF holding the
   image plus an invisible text layer in a font that covers every language.
3. The image is dropped from that page, and the invisible text is laid over
   the original page. The original page content is not changed or re-compressed.

Recognition runs on a private copy of the document, so it can run in a
background thread while the user's document stays untouched until the
results are applied in one undoable step.

Language data ("traineddata" files from tesseract-ocr/tessdata_fast, Apache
2.0) is looked for in, in order:
  - the folder in $FOLIO_TESSDATA, then $TESSDATA_PREFIX
  - Folio's own languages folder (see user_tessdata_dir), for extra languages
  - the languages bundled with Folio (English)
  - a Tesseract installation, if there is one
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

import pymupdf

OCR_DPI = 300
BUNDLED_TESSDATA = Path(__file__).resolve().parent.parent / "resources" / "tessdata"

# Language codes → names for the ones people most often need. Others show
# their Tesseract code.
LANGUAGE_NAMES = {
    "eng": "English", "fra": "French", "deu": "German", "spa": "Spanish",
    "ita": "Italian", "por": "Portuguese", "nld": "Dutch", "pol": "Polish",
    "rus": "Russian", "ukr": "Ukrainian", "ces": "Czech", "swe": "Swedish",
    "dan": "Danish", "nor": "Norwegian", "fin": "Finnish", "tur": "Turkish",
    "ell": "Greek", "heb": "Hebrew", "ara": "Arabic", "hin": "Hindi",
    "jpn": "Japanese", "kor": "Korean", "chi_sim": "Chinese (Simplified)",
    "chi_tra": "Chinese (Traditional)", "vie": "Vietnamese", "tha": "Thai",
    "ron": "Romanian", "hun": "Hungarian", "cat": "Catalan", "lat": "Latin",
}

LANGUAGE_DOWNLOAD_URL = "https://github.com/tesseract-ocr/tessdata_fast"


class OcrUnavailable(RuntimeError):
    pass


def user_tessdata_dir() -> Path:
    """Where users can drop extra .traineddata files."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "Folio" / "tessdata"


def _system_tessdata_dirs() -> list[Path]:
    if sys.platform == "win32":
        roots = [os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 os.environ.get("LOCALAPPDATA", "")]
        return [Path(r) / "Tesseract-OCR" / "tessdata" for r in roots if r]
    dirs = [Path("/usr/share/tessdata"), Path("/usr/local/share/tessdata"),
            Path("/opt/homebrew/share/tessdata")]
    for base in (Path("/usr/share/tesseract-ocr"), Path("/usr/share/tesseract")):
        if base.is_dir():
            dirs += sorted(base.glob("*/tessdata"), reverse=True)
    return dirs


def tessdata_dirs() -> list[Path]:
    """Candidate language folders, most preferred first (existing ones only)."""
    dirs: list[Path] = []
    for var in ("FOLIO_TESSDATA", "TESSDATA_PREFIX"):
        if os.environ.get(var):
            dirs.append(Path(os.environ[var]))
    dirs += [user_tessdata_dir(), BUNDLED_TESSDATA, *_system_tessdata_dirs()]
    seen, out = set(), []
    for d in dirs:
        key = str(d.resolve()) if d.exists() else str(d)
        if d.is_dir() and key not in seen:
            seen.add(key)
            out.append(d)
    return out


def available_languages() -> dict[str, Path]:
    """Language code → folder holding its data (first folder wins)."""
    langs: dict[str, Path] = {}
    for d in tessdata_dirs():
        for f in sorted(d.glob("*.traineddata")):
            code = f.stem
            if code not in ("osd", "equ") and code not in langs:
                langs[code] = d
    return langs


def language_name(code: str) -> str:
    return "+".join(LANGUAGE_NAMES.get(c, c) for c in code.split("+"))


def tessdata_for(language: str) -> str:
    """The folder to use for `language` (e.g. "eng" or "eng+deu").

    Tesseract reads all languages of one job from a single folder, so for a
    combination every part must be in the same folder.
    """
    parts = [p for p in language.split("+") if p]
    if not parts:
        raise OcrUnavailable("No OCR language chosen.")
    for d in tessdata_dirs():
        if all((d / f"{p}.traineddata").is_file() for p in parts):
            return str(d)
    langs = available_languages()
    missing = [p for p in parts if p not in langs]
    if missing:
        raise OcrUnavailable(
            f"No OCR data for {', '.join(language_name(m) for m in missing)}. "
            f"Download the .traineddata file from {LANGUAGE_DOWNLOAD_URL} and put it in "
            f"{user_tessdata_dir()}")
    # The languages exist but in different folders (e.g. bundled English plus a
    # downloaded language): copy them together into the user's folder once.
    target = user_tessdata_dir()
    target.mkdir(parents=True, exist_ok=True)
    for p in parts:
        dest = target / f"{p}.traineddata"
        if not dest.is_file():
            shutil.copyfile(langs[p] / f"{p}.traineddata", dest)
    return str(target)


@dataclass
class OcrResult:
    """Invisible-text overlays, one single-page PDF per recognized page."""
    language: str
    pages: dict[int, bytes] = field(default_factory=dict)
    words: dict[int, int] = field(default_factory=dict)   # words found per page
    cancelled: bool = False


def recognize(pdf: bytes, pages: Sequence[int], language: str = "eng",
              dpi: int = OCR_DPI,
              progress: Callable[[int, int], None] | None = None,
              cancelled: Callable[[], bool] | None = None) -> OcrResult:
    """Run OCR on `pages` of a PDF given as bytes. Safe to call from a thread.

    progress(done, total) is called after each page; if cancelled() returns
    True, recognition stops and the pages finished so far are returned.
    """
    tessdata = tessdata_for(language)
    result = OcrResult(language)
    doc = pymupdf.open("pdf", pdf)
    try:
        for n, i in enumerate(pages):
            if cancelled and cancelled():
                result.cancelled = True
                break
            pix = doc[i].get_pixmap(dpi=dpi, alpha=False)
            pix.set_dpi(dpi, dpi)  # so the OCR page has the same size in points
            try:
                data = pix.pdfocr_tobytes(language=language, tessdata=tessdata)
            except Exception as exc:  # MuPDF raises generic errors for bad data
                raise OcrUnavailable(f"OCR failed on page {i + 1}: {exc}") from exc
            overlay = pymupdf.open("pdf", data)
            page = overlay[0]
            # Keep only the invisible text: remove the drawing of the image and
            # the image itself, so the overlay adds a few KB, not a second scan.
            names = [img[7] for img in page.get_images()]
            for xref in page.get_contents():
                stream = overlay.xref_stream(xref)
                for name in names:
                    stream = stream.replace(f"/{name} Do".encode(), b"")
                overlay.update_stream(xref, stream)
            overlay.xref_set_key(page.xref, "Resources/XObject", "null")
            words = len(page.get_text("words"))
            if words:
                result.pages[i] = overlay.tobytes(garbage=3, deflate=True)
                result.words[i] = words
            overlay.close()
            if progress:
                progress(n + 1, len(pages))
    finally:
        doc.close()
    return result
