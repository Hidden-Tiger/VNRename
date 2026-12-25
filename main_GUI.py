"""VNRename with a graphical interface. See README.md.

The interface lives in vnrename/gui/. Naming, VNDB and renaming are the same
modules the terminal version (main_CLI.py) uses.
"""

import sys
import traceback
from pathlib import Path

try:
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QApplication, QMessageBox

    from vnrename.gui.style import AppStyle, apply_theme
    from vnrename.gui import window as window_module
    from vnrename.gui.window import MainWindow
except ModuleNotFoundError as missing:
    if missing.name not in ("requests", "PyQt6"):
        raise
    sys.exit(f"The package '{missing.name}' is not installed. Install what VNRename needs with:\n"
             f"    {sys.executable} -m pip install -r requirements.txt")


def report_crash(kind, error, trace) -> None:
    """Show unexpected errors. Without this, PyQt would close the program silently."""
    traceback.print_exception(kind, error, trace)
    box = QMessageBox(QMessageBox.Icon.Critical, "Unexpected error",
                      "Something went wrong. Renames that already finished are listed under History and undo.")
    box.setDetailedText("".join(traceback.format_exception(kind, error, trace)))
    box.exec()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("VNRename")
    app.setWindowIcon(QIcon(str(Path(window_module.__file__).with_name("icon.ico"))))
    app.setStyle(AppStyle())
    apply_theme(app)
    sys.excepthook = report_crash
    window = MainWindow()
    app.styleHints().colorSchemeChanged.connect(lambda _: (apply_theme(app), window.refresh_colours()))
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
