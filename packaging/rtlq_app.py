"""Entry point of the packaged rtlq desktop app (PyInstaller).

`rtlq.exe [design.v ...] [-f list.f] [--top T] ...` opens the window (same options as `rtlq gui`);
the app also starts itself as the Yosys child process (`--rtlq-yowasp-yosys ...`).
"""

import multiprocessing
import sys

from rtlq.gui.desktop import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
