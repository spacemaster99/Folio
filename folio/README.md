# Folio

A free and open-source PDF editor, built to become a real replacement for Adobe Acrobat and Nitro PDF.

Folio is written in Python. It uses [PySide6](https://doc.qt.io/qtforpython-6/) (Qt) for the interface and [PyMuPDF](https://pymupdf.readthedocs.io/) (MuPDF) as the PDF engine.

## What works today (v0.1)

| Area | Features |
|---|---|
| Viewing | Continuous scroll, zoom (Ctrl+wheel, fit width/page), page thumbnails, page number box, Find with highlighted matches |
| Pages | Drag thumbnails to reorder, rotate, delete, insert blank pages, insert pages from another PDF, **replace pages** with pages from another PDF, extract pages to a new PDF |
| Combine | **File ▸ Combine Files** merges several PDFs, in an order you choose, into a new document (or drop several PDFs on the window) |
| Stamps | **Page numbers** (format, position, start number, page range) and **text watermarks** (angle, color, opacity, in front of or behind content). Both read upright on rotated pages |
| Security | **File ▸ Protect**: AES-256 password to open, and/or restrictions (printing, copying, editing…) with a permissions password. Protected files you open stay protected when saved |
| Links | Existing links are kept through every edit, and you can click them: internal links jump to the page, web links open after you confirm |
| Markup | Highlight, underline, strikethrough (drag over text), sticky notes, text boxes, rectangles, ellipses, freehand drawing, placing images |
| Comments | A side panel lists every annotation. Click one to jump to it. Double-click to edit its text; Delete removes it |
| Forms | Fill text fields, checkboxes, radio buttons, combo boxes and list boxes. Fields are tinted on the page, and clicking one moves focus to its editor |
| Redaction | Mark areas, then **Edit ▸ Apply Redactions** removes the content underneath for good, not just covering it |
| OCR | **Tools ▸ Recognize Text** makes scanned pages searchable and selectable. Pages look the same: an invisible text layer is added. Runs in the background with a Stop button; skips pages that already have text. English is built in; add other languages by dropping [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast) `.traineddata` files into the languages folder (button in the dialog) |
| Printing | Pages that don't match the paper's orientation are turned to fill the sheet (like Acrobat's auto portrait/landscape) |
| Other | Undo/redo for every edit, text selection and copy, opening password-protected PDFs, document properties, drag and drop to open, safe saving (writes a temp file and swaps it in) |

## Run it

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
folio                      # or: folio some.pdf  /  python -m folio some.pdf
```

## Windows app

Folio is packaged as a normal Windows program: an installer that adds Start menu and (optionally) desktop shortcuts, puts Folio in the "Open with" menu for PDFs, lists it in **Settings ▸ Apps ▸ Default apps**, and has a regular uninstaller. It doesn't need admin rights.

**Easiest: let GitHub build it.** Push this project to a GitHub repository. The workflow in `.github/workflows/build-windows.yml` runs on a Windows machine, runs the tests, builds the app, checks that the built `.exe` actually opens a PDF, and builds the installer.
- On every push, download `Folio-Windows` from the run's **Artifacts** section. It contains `Folio-Setup-<version>.exe` and a portable `.zip`.
- Push a version tag (`git tag v0.1.0 && git push --tags`) to also publish a GitHub Release with the installer attached.

**Or build it on your own Windows PC.** You need Python 3.10+ from python.org and, for the installer, Inno Setup 6 (`winget install JRSoftware.InnoSetup`). Then, in PowerShell, from the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
```

This gives you `dist\Folio\Folio.exe` (portable) and `dist\installer\Folio-Setup-<version>.exe`.

Packaging files:

| File | Purpose |
|---|---|
| `packaging/folio.spec` | PyInstaller recipe: bundles Python, Qt and MuPDF, leaves out unused Qt modules, sets the icon and the Windows version info |
| `packaging/installer.iss` | Inno Setup script: installer, shortcuts, PDF file association, uninstaller |
| `packaging/build_windows.ps1` | One-command build: tests → bundle → smoke test → installer |
| `packaging/make_icon.py` | Regenerates `folio/resources/folio.ico` / `.png` |

**Unsigned-app warning:** until the `.exe` is code-signed, Windows SmartScreen shows "Windows protected your PC" the first time someone runs the installer (they click *More info ▸ Run anyway*). Removing that warning means signing with a code-signing certificate. Open-source projects can get one free through [SignPath Foundation](https://signpath.org/); Azure Trusted Signing is a low-cost paid option.

**Crash log:** a packaged app has no console, so unexpected errors are shown in a dialog and written to `%LOCALAPPDATA%\Folio\folio.log`.

## Tests

```bash
QT_QPA_PLATFORM=offscreen pytest
```

There are 99 tests. The engine tests cover every document operation, including coordinates on rotated pages. The UI tests drive the real window with mouse events to draw, highlight, select, delete, reorder pages, fill forms, search, undo and save.

## Architecture

```
folio/
  engine/
    base.py            Engine-neutral interface: Document, Rect, Annotation, FormField…
    mupdf_backend.py   The PyMuPDF implementation
  ui/
    session.py         Open document + undo stack (every edit goes through session.apply)
    page_view.py       Page canvas: lazy rendering, tools, overlays, text selection
    panels.py          Thumbnails, comments list, form-field editor
    main_window.py     Menus, toolbars, file/page commands, search
  app.py               Entry point
```

Key design rules:

- **The UI never imports a PDF library.** It only talks to `folio.engine`. That keeps the engine replaceable (see Licensing).
- **All coordinates are in display space.** They are in PDF points, measured from the page's top-left as shown, with rotation already applied. The backend handles converting rotated pages, and tests check it.
- **Every edit is undoable.** `DocumentSession.apply("Label", fn)` snapshots the document before and after. That is simple and correct. Memory use grows with file size × undo depth (capped at 50), so a later step is per-operation inverse commands for small edits.

## Licensing

The bundled OCR language data (`folio/resources/tessdata`, from tesseract-ocr/tessdata_fast) is Apache-2.0; its license is next to it.

PyMuPDF/MuPDF is **AGPL-3.0**, so Folio as distributed with it is AGPL-3.0-or-later (full text in `LICENSE`, also shown by the installer). When you share the installer, link to this source code, for example from the GitHub Release page. Qt (PySide6) is LGPL-3.0; the "one folder" build keeps Qt's DLLs as separate, replaceable files, as the LGPL requires.

If you later want a permissive license (MIT/Apache), write a second backend against `engine/base.py` using **pypdfium2** (Apache/BSD) for rendering and text, plus **pikepdf** (MPL-2.0) for structural edits. The UI would not need to change.

## Roadmap

1. **Editing existing text in place.** This is the feature no FOSS editor does well. The plan: read spans with font/size/color (`page.get_text("dict")`), let the user edit a line or paragraph in an overlay, redact the original span, then write the new text with `insert_htmlbox`/`TextWriter`, reusing the embedded font where it has the needed glyphs and falling back to a matching substitute where it doesn't.
2. **Moving and resizing annotations**, color and stroke pickers, and an annotation properties panel.
3. **Form authoring.** Create, move and delete fields, and set their properties.
4. **Digital signatures.** Sign with a certificate (via pyHanko) and verify existing signatures.
5. **OCR improvements:** detect and fix sideways or upside-down scans, straighten (deskew) crooked scans, and download languages from inside Folio.
6. **Export and conversion.** Export to images or text, convert images to PDF, compress/optimize, and PDF/A.
7. **Faster rendering** for large files: render in a background thread with progressive tiles.
8. **Tabs** for several documents, recent files, code signing, and Mac (.dmg) and Linux (Flatpak/AppImage) builds.
