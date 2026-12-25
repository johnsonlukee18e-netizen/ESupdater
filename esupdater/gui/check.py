"""ESUpdater.exe --check: looks for a new sector without a window, downloads it, notifies the user."""
from __future__ import annotations

import subprocess
from datetime import datetime

from PySide6.QtCore import QEventLoop, QLockFile, QTimer
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from .. import aeronav, schedule
from ..install import inspect, is_newer, looks_like_install
from ..paths import app_data
from ..state import State
from . import style
from .download import AeroNavDownloader

NOTICE_HOURS = 6  # the icon by the clock disappears after this; the next check brings it back


def _log(msg: str) -> None:
    try:
        with open(app_data() / "esupdater.log", "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  [w tle] {msg}\n")
    except OSError:
        pass


def _download(state: State) -> str:
    """'' if it worked, otherwise why not."""
    host, loop, result = QWidget(), QEventLoop(), ["Przekroczono czas."]
    d = AeroNavDownloader(host, state)
    d.finished.connect(lambda _path: (result.__setitem__(0, ""), loop.quit()))
    d.failed.connect(lambda msg: (result.__setitem__(0, msg), loop.quit()))
    QTimer.singleShot(5 * 60_000, loop.quit)
    d.start(interactive=False)
    loop.exec()
    d.shutdown()
    return result[0]


def run(app: QApplication, app_lock: QLockFile) -> int:
    """app_lock is held: the window is not open, so nobody else writes our files."""
    notice = QLockFile(str(app_data() / "notice.lock"))
    if not notice.tryLock(0):
        return 0  # yesterday's notification is still there
    state = State()
    install = state.install_dir
    if not install or not looks_like_install(install):
        return 0
    try:
        pkg = aeronav.full_package(aeronav.fetch_packages())
    except Exception as e:  # offline: tomorrow is another day
        _log(f"Nie udało się sprawdzić AeroNav: {e}")
        return 1
    if not pkg or not is_newer(pkg, inspect(install)):
        return 0
    why = "" if aeronav.downloaded(pkg) else _download(state)
    _log(f"Nowy AIRAC {pkg.label} v{pkg.version}: " + (why or "paczka pobrana"))
    app_lock.unlock()

    tray = QSystemTrayIcon(style.app_icon())
    tray.setToolTip(f"Nowy sektor AIRAC {pkg.label}")

    def open_app(*_):
        subprocess.Popen(schedule.command(), close_fds=True)
        app.quit()

    menu = QMenu()
    menu.addAction("Otwórz", open_app)
    menu.addAction("Zamknij", app.quit)
    tray.setContextMenu(menu)
    tray.activated.connect(lambda why: why == QSystemTrayIcon.Trigger and open_app())
    tray.messageClicked.connect(open_app)
    tray.show()
    tray.showMessage(f"Nowy sektor AIRAC {pkg.label}",
                     "Kliknij, aby pobrać i zainstalować." if why else "Paczka już pobrana. Kliknij, aby zainstalować.",
                     style.app_icon(), 15_000)
    app.setQuitOnLastWindowClosed(False)
    QTimer.singleShot(NOTICE_HOURS * 3_600_000, app.quit)
    code = app.exec()
    tray.hide()
    return code
