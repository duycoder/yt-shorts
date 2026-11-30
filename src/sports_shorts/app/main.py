"""Start the Windows desktop application."""

from __future__ import annotations

import logging
import os
import sys

# On the tested Windows GPU, playback advanced but Qt's default texture
# conversion displayed no frames. Disable it by default; an existing user value
# still takes precedence so the setting can be changed per machine.
if os.name == "nt":
    os.environ.setdefault("QT_DISABLE_HW_TEXTURES_CONVERSION", "1")

from PySide6.QtWidgets import QApplication, QMessageBox

from sports_shorts.core.i18n import set_language
from sports_shorts.core.logging_config import configure_logging
from sports_shorts.core.runtime_config import RuntimeSettingsStore
from sports_shorts.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("AI Sports Shorts Generator")
    app.setOrganizationName("AI Sports Shorts Generator")
    set_language(RuntimeSettingsStore().load().language)
    try:
        configure_logging()
    except OSError as exc:
        logging.basicConfig(level=logging.INFO)
        QMessageBox.warning(
            None,
            "Logging unavailable",
            f"The application could not create its local log file. You can continue, but errors will not be saved.\n\n{exc}",
        )
    window = MainWindow()
    window.reopen_last_project_if_available()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
