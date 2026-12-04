# PyInstaller build spec for Folio.
#
#   pyinstaller --noconfirm packaging/folio.spec
#
# Produces dist/Folio/ containing Folio.exe (Windows) or Folio (Linux/macOS)
# plus everything it needs. "One folder" mode starts much faster than a single
# self-extracting exe and is what the installer packages.

import re
import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
VERSION = re.search(r'__version__\s*=\s*"([^"]+)"',
                    (ROOT / "folio" / "__init__.py").read_text()).group(1)

# Qt modules Folio never uses. Leaving them out keeps the download much smaller.
EXCLUDES = [
    "tkinter",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel", "PySide6.QtWebSockets", "PySide6.QtWebView",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQuick3D",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DExtras",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
    "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning", "PySide6.QtLocation",
    "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtSql", "PySide6.QtTest",
    "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtSpatialAudio",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtStateMachine",
    "PySide6.QtTextToSpeech", "PySide6.QtHttpServer",
    # Optional extras PyMuPDF/Pillow can use but Folio doesn't. Excluding them
    # stops PyInstaller from bundling them if they happen to be installed.
    "pymupdf.layout", "numpy", "pandas", "scipy", "matplotlib", "lxml", "PIL",
    "gi", "IPython", "jedi", "onnxruntime", "fontTools",
]

# Files the PySide6/PyMuPDF hooks collect that Folio never loads.
DROP = (
    "qt6qml", "qt6quick", "virtualkeyboard", "qt6pdf", "qt6webengine",
    "opengl32sw",                       # 20 MB software OpenGL; Folio paints with raster
    "pymupdf/layout", "pymupdf\\layout", "pymupdf/mupdf-devel", "pymupdf\\mupdf-devel",
)


def _keep(entry) -> bool:
    name = entry[0].lower()
    return not any(d in name for d in DROP)


a = Analysis(
    [str(ROOT / "packaging" / "folio_launcher.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "folio" / "resources"), "folio/resources")],
    hiddenimports=["PySide6.QtPrintSupport"],
    excludes=EXCLUDES,
    noarchive=False,
)
a.binaries = [e for e in a.binaries if _keep(e)]
a.datas = [e for e in a.datas if _keep(e)]
pyz = PYZ(a.pure)

version_info = None
if sys.platform == "win32":
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo,
        VarStruct, VSVersionInfo,
    )
    nums = tuple(int(x) for x in (VERSION.split(".") + ["0"] * 4)[:4])
    version_info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=nums, prodvers=nums),
        kids=[
            StringFileInfo([StringTable("040904B0", [
                StringStruct("CompanyName", "Folio contributors"),
                StringStruct("FileDescription", "Folio PDF Editor"),
                StringStruct("FileVersion", VERSION),
                StringStruct("InternalName", "Folio"),
                StringStruct("LegalCopyright", "AGPL-3.0-or-later"),
                StringStruct("OriginalFilename", "Folio.exe"),
                StringStruct("ProductName", "Folio"),
                StringStruct("ProductVersion", VERSION),
            ])]),
            VarFileInfo([VarStruct("Translation", [1033, 1200])]),
        ],
    )

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Folio",
    console=False,          # windowed app: no console window on Windows
    icon=str(ROOT / "folio" / "resources" / "folio.ico"),
    version=version_info,
    upx=False,              # UPX-packed exes trigger antivirus false positives
)
coll = COLLECT(exe, a.binaries, a.datas, name="Folio", upx=False)
