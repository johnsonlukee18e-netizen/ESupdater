import sys

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication, QMessageBox


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("ESUpdater")
    app.setStyle("Fusion")

    from esupdater.gui import style
    from esupdater.paths import app_data

    app.setPalette(style.palette())
    app.setStyleSheet(style.qss())
    app.setWindowIcon(style.app_icon())

    if "--selftest-web" in sys.argv:
        return _selftest_web(app)

    lock = QLockFile(str(app_data() / "app.lock"))
    lock.setStaleLockTime(0)  # held as long as we run; a crashed process is recognised by its PID
    background = "--check" in sys.argv
    if not lock.tryLock(200):
        if not background:
            QMessageBox.information(None, "ESUpdater", "Program jest już otwarty albo właśnie pobiera sektor w tle.")
        return 0
    if background:
        from esupdater.gui import check

        return check.run(app, lock)

    from esupdater.gui.main_window import MainWindow

    w = MainWindow()
    w.show()
    code = app.exec()
    w.downloader.shutdown()
    return code


def _selftest_web(app) -> int:
    """ESUpdater.exe --selftest-web: can the embedded browser reach AeroNav, and do we recognise
    VATSIM's login form? Nothing is typed or sent. Writes %LOCALAPPDATA%\\ESUpdater\\selftest.txt."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QWidget

    from esupdater.aeronav import FIND_LINK_JS
    from esupdater.gui import download as dl
    from esupdater.paths import AERONAV_LOGIN_URL, AERONAV_URL, app_data
    from esupdater.state import State

    lines: list[str] = []
    host = QWidget()
    d = dl.AeroNavDownloader(host, State())  # idle: only its browser is used

    def finish(line: str) -> None:
        lines.append(line)
        (app_data() / "selftest.txt").write_text("\n".join(lines) + "\n", "utf-8")
        app.quit()

    def aeronav(result: str) -> None:
        d.browser.loaded.disconnect(aeronav)
        d.browser.js(FIND_LINK_JS, lambda r: (lines.append(f"aeronav: {result} link={r!r}"),
                                              d.browser.load(AERONAV_LOGIN_URL), vatsim()))

    def vatsim() -> None:
        d.browser.js(dl._js(dl._HAS_FORM_JS, d.site),
                     lambda form: finish("vatsim: form") if form else QTimer.singleShot(500, vatsim))

    d.browser.loaded.connect(aeronav)
    d.browser.failed.connect(finish)
    d.browser.load(AERONAV_URL)
    QTimer.singleShot(45000, lambda: finish(f"timeout at {d.browser.url()} ({d.browser.title()})"))
    code = app.exec()
    d.shutdown()
    return code


if __name__ == "__main__":
    sys.exit(main())
