"""Launcher used by PyInstaller as the executable's entry point."""

import sys

from folio.app import main

if __name__ == "__main__":
    sys.exit(main())
