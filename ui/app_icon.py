"""Application icon (taskbar / window title bar) and desktop integration.

* ``set_app_identity()`` must be called before the QApplication is created: on
  Windows it gives the process its own AppUserModelID, so the taskbar shows the
  sequencer's icon instead of python.exe's.
* ``apply_app_icon(app)`` sets the icon for every window of the application and,
  on Linux, the desktop file name the window manager uses to match the window to
  ``sans_sequencer.desktop`` (needed by GNOME / Wayland, which ignore window icons).
* ``install_desktop_entry()`` writes that .desktop file and the icons into the
  user's ~/.local/share (``python -m sans_sequencer --install-desktop-entry``).
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

RESOURCES = Path(__file__).resolve().parent / "resources"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
APP_ID = "sans_sequencer"
WINDOWS_APP_USER_MODEL_ID = "ISIS.SANSSequencer"


def icon_files() -> list:
    return [RESOURCES / f"{APP_ID}_{s}.png" for s in ICON_SIZES if (RESOURCES / f"{APP_ID}_{s}.png").is_file()]


def set_app_identity() -> None:
    """Call before creating the QApplication."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(WINDOWS_APP_USER_MODEL_ID)
        except Exception:
            pass


def app_icon():
    from PySide6.QtGui import QIcon

    icon = QIcon()
    for path in icon_files():
        icon.addFile(str(path))
    return icon


def apply_app_icon(app) -> None:
    icon = app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    if sys.platform.startswith("linux"):
        app.setDesktopFileName(APP_ID)


def install_desktop_entry(python: str = sys.executable) -> Path:
    """Install sans_sequencer.desktop + hicolor icons for the current user (Linux)."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    for size in ICON_SIZES:
        src = RESOURCES / f"{APP_ID}_{size}.png"
        if src.is_file():
            dest = data / "icons" / "hicolor" / f"{size}x{size}" / "apps" / f"{APP_ID}.png"
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
    package_parent = Path(__file__).resolve().parent.parent.parent
    entry = data / "applications" / f"{APP_ID}.desktop"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=SANS Sequencer\n"
        "Comment=Run ISIS SANS measurement sequences\n"
        f"Exec=env PYTHONPATH={package_parent} {python} -m sans_sequencer %f\n"
        f"Icon={APP_ID}\n"
        f"StartupWMClass={APP_ID}\n"
        "Terminal=false\n"
        "Categories=Science;Physics;\n",
        encoding="utf-8",
    )
    return entry
