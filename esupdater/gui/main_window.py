from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFileDialog,
                               QFrame, QHBoxLayout, QHeaderView, QLabel, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QStackedWidget,
                               QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from .. import APP_NAME, __version__, aeronav, backup, credentials, merge, plugins, schedule
from .. import settings_backup as sb
from ..install import euroscope_running, find_euroscope, inspect, is_empty, is_newer, looks_like_install
from ..paths import AERONAV_URL, FIR, app_data, sub
from ..state import State
from . import style, workers
from .download import AeroNavDownloader
from .restore_dialog import RestoreDialog

LOG_FILE = app_data() / "esupdater.log"


def _h(text: str, name: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName(name)
    return lab


def _btn(text: str, primary: bool = False) -> QPushButton:
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    b.setCursor(Qt.PointingHandCursor)
    return b


def _size(n: int) -> str:
    return f"{n / 1_048_576:.1f} MB" if n >= 1_048_576 else f"{n / 1024:.0f} kB"


class ValuePanel(QFrame):
    def __init__(self, caption: str):
        super().__init__(objectName="panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(2)
        lay.addWidget(_h(caption.upper(), "panelCaption"))
        self.value = _h("—", "bigValue")
        self.detail = _h("", "monoSmall")
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.value)
        lay.addWidget(self.detail)

    def set(self, value: str, detail: str = "") -> None:
        self.value.setText(value)
        self.detail.setText(detail)


class StatusLine(QWidget):
    def __init__(self):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.dot = QLabel()
        self.dot.setFixedSize(9, 9)
        self.text = QLabel()
        lay.addWidget(self.dot)
        lay.addWidget(self.text, 1)
        self.set("", style.MUTED)

    def set(self, text: str, color: str) -> None:
        self.dot.setStyleSheet(f"background:{color}; border-radius:4px;")
        self.dot.setVisible(bool(text))
        self.text.setText(text)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.state = State()
        self.available: aeronav.Package | None = None
        self.plan: merge.Plan | None = None
        self.plan_label = ""
        self.plan_pkg = ""
        self._backups: list[backup.Backup] = []
        self._copies: list[sb.Copy] = []
        self.plugin_status: list[plugins.PluginStatus] = []
        self.busy = False
        self.start_after = False  # "update and start EuroScope" was clicked

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(style.app_icon())
        self.resize(1040, 680)
        self.setMinimumSize(880, 560)

        root = QWidget()
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        h.addWidget(self._sidebar())
        self.pages = QStackedWidget(objectName="content")
        h.addWidget(self.pages, 1)
        self.setCentralWidget(root)

        self.pages.addWidget(self._sector_page())
        self.pages.addWidget(self._plugins_page())
        self.pages.addWidget(self._backups_page())
        self.pages.addWidget(self._log_page())

        self.downloader = AeroNavDownloader(self, self.state)
        self.downloader.status.connect(self._dl_status)
        self.downloader.progress.connect(self._dl_progress)
        self.downloader.finished.connect(self._dl_finished)
        self.downloader.failed.connect(self._dl_failed)
        self.downloader.account_changed.connect(self._refresh_account)

        self._refresh_account()
        self._load_install()
        if self.state.data.get("notify") and getattr(sys, "frozen", False):
            workers.run(schedule.enable)  # the program may have been moved
        shutil.rmtree(app_data() / "web", ignore_errors=True)  # browser data of versions before 1.2

    # ================================================================ layout
    def _sidebar(self) -> QWidget:
        side = QWidget(objectName="sidebar")
        side.setFixedWidth(210)
        v = QVBoxLayout(side)
        v.setContentsMargins(0, 18, 0, 16)
        v.setSpacing(0)
        head = QVBoxLayout()
        head.setContentsMargins(18, 0, 18, 18)
        head.addWidget(_h(f"{FIR} Updater", "brand"))
        v.addLayout(head)

        self.nav = QButtonGroup(self)
        for i, name in enumerate(("Sektor", "Pluginy", "Kopie zapasowe", "Dziennik")):
            b = QPushButton(name, objectName="navButton")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            self.nav.addButton(b, i)
            v.addWidget(b)
        self.nav.button(0).setChecked(True)
        self.nav.idClicked.connect(self._go)
        v.addStretch(1)

        foot = QVBoxLayout()
        foot.setContentsMargins(18, 0, 18, 0)
        foot.setSpacing(3)
        foot.addWidget(_h("FOLDER EUROSCOPE", "sideLabel"))
        self.path_label = _h("nie wybrano", "sidePath")
        self.path_label.setWordWrap(True)
        foot.addWidget(self.path_label)
        change = QPushButton("Zmień folder…", objectName="sideLink")
        change.setCursor(Qt.PointingHandCursor)
        change.clicked.connect(self._choose_install)
        foot.addWidget(change)
        opn = QPushButton("Otwórz w Eksploratorze", objectName="sideLink")
        opn.setCursor(Qt.PointingHandCursor)
        opn.clicked.connect(lambda: self.install and os.startfile(self.install))
        foot.addWidget(opn)
        foot.addSpacing(14)
        foot.addWidget(_h(f"v{__version__}", "brandSub"))
        v.addLayout(foot)
        return side

    def _page(self, title: str) -> tuple[QWidget, QVBoxLayout]:
        w = QWidget(objectName="content")
        v = QVBoxLayout(w)
        v.setContentsMargins(32, 26, 32, 24)
        v.setSpacing(14)
        head = QVBoxLayout()
        head.setSpacing(2)
        head.addWidget(_h(title, "pageTitle"))
        v.addLayout(head)
        return w, v

    # ---------------------------------------------------------------- sector
    def _sector_page(self) -> QWidget:
        w, v = self._page("Sektor")

        row = QHBoxLayout()
        row.setSpacing(12)
        self.p_installed = ValuePanel("Zainstalowany AIRAC")
        self.p_available = ValuePanel("Na AeroNav")
        row.addWidget(self.p_installed)
        row.addWidget(self.p_available)
        v.addLayout(row)

        self.sector_status = StatusLine()
        v.addWidget(self.sector_status)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.b_download = _btn("Pobierz aktualizację", primary=True)
        self.b_download.clicked.connect(lambda: self._start_download())
        self.b_zip = _btn("Wczytaj ZIP…")
        self.b_zip.clicked.connect(self._pick_zip)
        self.b_refresh = _btn("Sprawdź")
        self.b_refresh.clicked.connect(self._check_remote)
        self.b_launch = _btn("Uruchom EuroScope")
        self.b_launch.clicked.connect(self._launch_clicked)
        btns.addWidget(self.b_download)
        btns.addWidget(self.b_launch)
        btns.addWidget(self.b_zip)
        btns.addWidget(self.b_refresh)
        btns.addStretch(1)
        site = QPushButton("files.aero-nav.com ↗", objectName="sideLink")
        site.setStyleSheet(f"color:{style.ACCENT};")
        site.setCursor(Qt.PointingHandCursor)
        site.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(AERONAV_URL)))
        btns.addWidget(site)
        v.addLayout(btns)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.progress_text = _h("", "muted")
        self.progress_text.hide()
        v.addWidget(self.progress)
        v.addWidget(self.progress_text)

        # review
        self.review = QWidget()
        rv = QVBoxLayout(self.review)
        rv.setContentsMargins(0, 6, 0, 0)
        rv.setSpacing(8)
        rh = QHBoxLayout()
        rh.addWidget(_h("Co się zmieni", "sectionTitle"))
        rh.addStretch(1)
        self.review_summary = _h("", "muted")
        rh.addWidget(self.review_summary)
        rv.addLayout(rh)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Plik", "Działanie", "Uwagi"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setStretchLastSection(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Interactive)
        self.tree.setColumnWidth(0, 360)
        self.tree.setColumnWidth(1, 150)
        rv.addWidget(self.tree, 1)
        rb = QHBoxLayout()
        rb.addStretch(1)
        self.b_cancel_plan = _btn("Anuluj")
        self.b_cancel_plan.clicked.connect(self._drop_plan)
        self.b_apply = _btn("Zainstaluj aktualizację", primary=True)
        self.b_apply.clicked.connect(self._apply)
        rb.addWidget(self.b_cancel_plan)
        rb.addWidget(self.b_apply)
        rv.addLayout(rb)
        self.review.hide()
        v.addWidget(self.review, 1)

        self.sector_spacer = QWidget()
        v.addWidget(self.sector_spacer, 1)

        foot = QHBoxLayout()
        foot.setSpacing(12)
        self.notify = QCheckBox("Sprawdzaj codziennie i powiadamiaj o nowym AIRAC")
        self.notify.setToolTip("Zadanie w Harmonogramie Windows, codziennie o 18:00 lub po włączeniu komputera")
        self.notify.setChecked(bool(self.state.data.get("notify")))
        self.notify.clicked.connect(self._set_notify)
        foot.addWidget(self.notify)
        foot.addStretch(1)
        self.account = _h("", "muted")
        foot.addWidget(self.account)
        lo = self.b_logout = QPushButton(objectName="sideLink")
        lo.setStyleSheet(f"color:{style.ACCENT};")
        lo.setCursor(Qt.PointingHandCursor)
        lo.clicked.connect(self._logout)
        foot.addWidget(lo)
        v.addLayout(foot)
        return w

    # ---------------------------------------------------------------- plugins
    def _plugins_page(self) -> QWidget:
        w, v = self._page("Pluginy")
        self.ptable = QTableWidget(0, 6)
        self.ptable.setHorizontalHeaderLabels(["", "Plugin", "Zainstalowana", "Najnowsza", "Wydano", "Stan"])
        self.ptable.verticalHeader().hide()
        self.ptable.setAlternatingRowColors(True)
        self.ptable.setSelectionMode(QAbstractItemView.NoSelection)
        self.ptable.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.ptable.setShowGrid(False)
        hh = self.ptable.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        self.ptable.setColumnWidth(0, 36)
        for c, wdt in ((1, 170), (2, 130), (3, 130), (4, 100)):
            self.ptable.setColumnWidth(c, wdt)
        hh.setStretchLastSection(True)
        v.addWidget(self.ptable, 1)

        self.plugin_status_line = StatusLine()
        v.addWidget(self.plugin_status_line)
        row = QHBoxLayout()
        self.b_pcheck = _btn("Sprawdź")
        self.b_pcheck.clicked.connect(self._check_plugins)
        self.b_pupdate = _btn("Zainstaluj zaznaczone", primary=True)
        self.b_pupdate.clicked.connect(self._update_plugins)
        self.b_pupdate.setEnabled(False)
        row.addWidget(self.b_pcheck)
        row.addStretch(1)
        row.addWidget(self.b_pupdate)
        v.addLayout(row)
        return w

    # ---------------------------------------------------------------- backups
    @staticmethod
    def _backup_table(headers: list[str], widths: dict[int, int], stretch: int) -> QTableWidget:
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().hide()
        t.setAlternatingRowColors(True)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setShowGrid(False)
        t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        t.horizontalHeader().setHighlightSections(False)
        t.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.Stretch)
        for c, w in widths.items():
            t.setColumnWidth(c, w)
        return t

    def _backups_page(self) -> QWidget:
        w, v = self._page("Kopie zapasowe")

        v.addWidget(_h("Ustawienia", "sectionTitle"))
        self.stable = self._backup_table(["Utworzono", "Powód", "AIRAC", "Plików", "Rozmiar"],
                                         {0: 160, 2: 90, 3: 70, 4: 90}, 1)
        self.stable.doubleClicked.connect(lambda _: self._restore_settings())
        v.addWidget(self.stable, 1)
        row = QHBoxLayout()
        self.b_scopy = _btn("Zrób kopię")
        self.b_scopy.clicked.connect(self._copy_settings)
        self.b_sexport = _btn("Eksportuj…")
        self.b_sexport.clicked.connect(self._export_settings)
        self.b_simport = _btn("Wczytaj z pliku…")
        self.b_simport.clicked.connect(self._import_settings)
        self.b_srestore = _btn("Przywróć…", primary=True)
        self.b_srestore.clicked.connect(self._restore_settings)
        for b in (self.b_scopy, self.b_sexport, self.b_simport):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.b_srestore)
        v.addLayout(row)

        v.addSpacing(6)
        v.addWidget(_h("Cały folder", "sectionTitle"))
        self.btable = self._backup_table(["Utworzono", "Powód", "Rozmiar"], {0: 160, 2: 90}, 1)
        v.addWidget(self.btable, 1)
        row = QHBoxLayout()
        self.b_backup_now = _btn("Zrób kopię")
        self.b_backup_now.clicked.connect(self._backup_now)
        b_open = _btn("Otwórz folder kopii")
        b_open.clicked.connect(lambda: self.install and os.startfile(backup._dir(self.install)))
        self.b_restore = _btn("Przywróć…")
        self.b_restore.clicked.connect(self._restore)
        row.addWidget(self.b_backup_now)
        row.addWidget(b_open)
        row.addStretch(1)
        row.addWidget(self.b_restore)
        v.addLayout(row)
        self.backup_status = StatusLine()
        v.addWidget(self.backup_status)
        return w

    def _log_page(self) -> QWidget:
        w, v = self._page("Dziennik")
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        v.addWidget(self.log_view, 1)
        return w

    # ================================================================ helpers
    @property
    def install(self) -> Path | None:
        return self.state.install_dir

    def log(self, msg: str) -> None:
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
        self.log_view.appendPlainText(line)
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass

    def _go(self, i: int) -> None:
        self.pages.setCurrentIndex(i)
        if i == 1 and not self.plugin_status and self.install:
            self._check_plugins()
        if i == 2:
            self._refresh_backups()

    def _set_busy(self, busy: bool, text: str = "") -> None:
        """One long operation at a time (download, install, plugin update, backup, restore)."""
        self.busy = busy
        valid = bool(self.install and (looks_like_install(self.install) or is_empty(self.install)))
        for b in (self.b_zip, self.b_refresh, self.b_apply, self.b_cancel_plan, self.b_logout,
                  self.b_pcheck, self.b_restore, self.b_backup_now,
                  self.b_scopy, self.b_sexport, self.b_simport, self.b_srestore):
            b.setEnabled(not busy)
        self.b_download.setEnabled(not busy and valid)
        self.b_launch.setEnabled(not busy and valid)
        self.b_zip.setEnabled(not busy and valid)
        self.b_pupdate.setEnabled(not busy and any(self._checked_plugins()))
        self.progress.setVisible(busy)
        if busy:
            self.progress.setRange(0, 0)
        self.progress_text.setText(text)
        self.progress_text.setVisible(busy)
        self.backup_status.set(text if busy else "", style.MUTED)

    def _error(self, title: str, msg: str, tb: str = "") -> None:
        self.log(f"BŁĄD: {msg}")
        if tb:
            self.log(tb.rstrip())
        QMessageBox.warning(self, title, msg)

    def _es_closed(self) -> bool:
        while euroscope_running():
            r = QMessageBox.question(
                self, "EuroScope jest uruchomiony",
                "Zamknij EuroScope przed zmianą plików – inaczej przy wyjściu nadpisze profil i widoki.\n\n"
                "Kliknij Ponów po zamknięciu.",
                QMessageBox.Retry | QMessageBox.Cancel)
            if r != QMessageBox.Retry:
                return False
        return True

    # ================================================================ install folder
    def _load_install(self) -> None:
        p = self.install
        if p and looks_like_install(p):
            self.path_label.setText(str(p))
            info = inspect(p)
            self.p_installed.set(info.label, info.sector.name if info.sector else "brak pliku .sct")
            self.log(f"Folder: {p}  ·  AIRAC {info.label}  ·  profile: {', '.join(info.profiles)}")
            self._auto_copy()
            self._check_remote()
        elif p and is_empty(p):
            self.path_label.setText(str(p))
            self.p_installed.set("—", "pierwsza instalacja")
            self._set_busy(False)
            self._check_remote()
        else:
            self.path_label.setText("nie wybrano")
            self.p_installed.set("—", "wskaż folder z plikami .prf")
            self.sector_status.set("Wskaż folder z sektorem albo pusty folder na pierwszą instalację.", style.WARN)
            self.b_download.setEnabled(False)
            self.b_launch.setEnabled(False)
            self.b_zip.setEnabled(False)

    def _choose_install(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Folder sektora EuroScope", str(self.install or "C:\\"))
        if not d:
            return
        p = Path(d)
        if is_empty(p):
            if QMessageBox.question(self, "Pierwsza instalacja", f"Zainstalować sektor {FIR} w {p}?") != QMessageBox.Yes:
                return
        elif not looks_like_install(p):
            QMessageBox.information(self, "To nie ten folder",
                                    f"W tym folderze nie ma sektora {FIR}, ale są inne pliki.\n"
                                    "Wskaż folder z plikami .prf albo pusty.")
            return
        self.state.install_dir = p
        self.plugin_status = []
        self.ptable.setRowCount(0)
        self._drop_plan()
        self._set_busy(False)
        self._load_install()

    # ================================================================ remote check
    def _check_remote(self) -> None:
        self.p_available.set("…", "sprawdzanie")
        workers.run(aeronav.fetch_packages, on_done=self._remote_done,
                    on_fail=lambda m, tb: (self.p_available.set("?", "brak połączenia"),
                                           self.sector_status.set(f"Nie udało się sprawdzić AeroNav: {m}", style.BAD)))

    def _remote_done(self, pkgs) -> None:
        pkg = aeronav.full_package(pkgs)
        self.available = pkg
        if not pkg:
            self.p_available.set("?", "brak paczki ES na stronie")
            return
        self.p_available.set(pkg.label, f"wydano {pkg.released}  ·  wersja {pkg.version}")
        if not self.install:
            return
        if self.plan or self.busy:
            return
        if not looks_like_install(self.install):
            self.sector_status.set(f"Gotowe do instalacji: AIRAC {pkg.label}.", style.ACCENT)
        elif self._newer():
            ready = " Paczka już pobrana." if aeronav.downloaded(pkg) else ""
            self.sector_status.set(f"Dostępna nowa paczka: AIRAC {pkg.label}.{ready}", style.WARN)
        else:
            self.sector_status.set("Masz aktualny sektor.", style.OK)
        self._refresh_buttons()
        self.log(f"AeroNav: {pkg.name} AIRAC {pkg.label} v{pkg.version} ({pkg.released})")

    def _newer(self) -> bool:
        return bool(self.available and self.install and is_newer(self.available, inspect(self.install)))

    def _refresh_buttons(self) -> None:
        newer = self._newer()
        first = not (self.install and looks_like_install(self.install))
        self.b_download.setText("Zainstaluj" if first else "Aktualizuj" if newer else "Zainstaluj ponownie")
        self.b_launch.setText("Aktualizuj i uruchom EuroScope" if newer and not first else "Uruchom EuroScope")

    @staticmethod
    def _pkg_label(pkg: aeronav.Package) -> str:
        return f"{pkg.airac}/{pkg.revision:02d} v{pkg.version}"

    # ================================================================ download
    def _launch_clicked(self) -> None:
        if self._newer():
            self._start_download(start_after=True)
        else:
            self._start_euroscope()

    def _start_euroscope(self) -> None:
        saved = self.state.data.get("euroscope")
        exe = Path(saved) if saved and Path(saved).is_file() else find_euroscope()
        if not exe:
            f, _ = QFileDialog.getOpenFileName(self, "Gdzie jest EuroScope?", "C:\\", "EuroScope.exe (EuroScope.exe)")
            if not f:
                return
            exe = Path(f)
            self.state.data["euroscope"] = f
            self.state.save()
        try:
            os.startfile(exe, cwd=str(exe.parent))
            self.log(f"Uruchomiono {exe}")
        except OSError as e:
            self._error("Nie udało się uruchomić EuroScope", str(e))

    def _start_download(self, start_after: bool = False) -> None:
        if not self.install:
            return
        self._drop_plan()
        self.start_after = start_after
        ready = aeronav.downloaded(self.available)
        if ready:
            self.log(f"Paczka już pobrana: {ready}")
            self._prepare(ready, self._pkg_label(self.available))
            return
        self._set_busy(True, "Łączenie z AeroNav…")
        self.log("Start pobierania z AeroNav")
        self.downloader.start()

    def _dl_status(self, s: str) -> None:
        self.progress_text.setText(s)
        self.log(s)

    def _dl_progress(self, got: int, total: int) -> None:
        if total > 0:
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(got * 1000 / total))
            self.progress_text.setText(f"Pobieranie paczki…  {_size(got)} / {_size(total)}")
        else:
            self.progress_text.setText(f"Pobieranie paczki…  {_size(got)}")

    def _dl_finished(self, path: str) -> None:
        self.log(f"Pobrano: {path}")
        label = self._pkg_label(self.available) if self.available else ""
        self._prepare(Path(path), label)

    def _dl_failed(self, msg: str) -> None:
        self._set_busy(False)
        self.log(msg)
        self.sector_status.set(msg.split("\n")[0], style.BAD)

    def _refresh_account(self) -> None:
        login = credentials.load()
        self.account.setText(f"VATSIM {login.user} – zapamiętany" if login else "")
        self.b_logout.setText("Zapomnij" if login else "Wyloguj z AeroNav")
        self.b_logout.setToolTip("Usuwa zapamiętane hasło i wylogowuje z AeroNav" if login else "")

    def _set_notify(self, on: bool) -> None:
        try:
            schedule.enable() if on else schedule.disable()
        except (OSError, subprocess.SubprocessError) as e:
            self.notify.setChecked(not on)
            self._error("Nie udało się zmienić powiadomień", str(e))
            return
        self.state.data["notify"] = on
        self.state.save()
        self.log("Codzienne sprawdzanie: " + ("włączone" if on else "wyłączone"))

    def _logout(self) -> None:
        had = credentials.load() is not None
        self.downloader.clear_login()
        if self.downloader.forget():
            msg = "Wylogowano i usunięto zapamiętane hasło." if had else "Wylogowano z AeroNav."
            self.log(msg)
            self.sector_status.set(msg, style.MUTED)

    def _pick_zip(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Paczka sektora (ZIP)", str(Path.home() / "Downloads"),
                                           "Archiwum ZIP (*.zip)")
        if f:
            self.start_after = False
            self._prepare(Path(f), "")  # unknown AeroNav version – shown by AIRAC only

    # ================================================================ plan
    def _prepare(self, zpath: Path, label: str) -> None:
        self._set_busy(True, "Rozpakowywanie i porównywanie plików…")
        install = self.install

        def job():
            if not zipfile.is_zipfile(zpath):
                raise ValueError("Pobrany plik nie jest archiwum ZIP.")
            staging_root = sub("staging")
            for old in staging_root.iterdir():
                shutil.rmtree(old, ignore_errors=True)
            dest = staging_root / time.strftime("%Y%m%d-%H%M%S")
            with zipfile.ZipFile(zpath) as z:
                z.extractall(dest)
            return merge.build_plan(install, dest, self.state)

        workers.run(job, on_done=lambda plan: self._show_plan(plan, label),
                    on_fail=lambda m, tb: (self._set_busy(False), self._error("Nie można przygotować aktualizacji", m, tb)))

    def _show_plan(self, plan: merge.Plan, package_id: str) -> None:
        self._set_busy(False)
        self.plan, self.plan_pkg = plan, package_id
        self.plan_label = package_id or (f"{plan.airac[0]}/{plan.airac[1]:02d}" if plan.airac[0] else plan.new_sector)
        self.tree.clear()
        groups = [
            ("Do decyzji", lambda a: a.kind == merge.KEEP or (a.needs_attention and a.kind not in (merge.MERGE,))),
            ("Scalane", lambda a: a.kind == merge.MERGE),
            ("Aktualizowane", lambda a: a.kind == merge.UPDATE),
            ("Nowe", lambda a: a.kind == merge.ADD),
            ("Usuwane", lambda a: a.kind == merge.REMOVE),
        ]
        used = set()
        for title, pred in groups:
            items = [a for a in plan.actions if id(a) not in used and pred(a)]
            if not items:
                continue
            used.update(id(a) for a in items)
            top = QTreeWidgetItem([f"{title}  ({len(items)})"])
            f = top.font(0)
            f.setBold(True)
            top.setFont(0, f)
            top.setFirstColumnSpanned(True)
            self.tree.addTopLevelItem(top)
            for a in items:
                it = QTreeWidgetItem([a.rel, "", a.note])
                it.setToolTip(0, a.rel)
                it.setToolTip(2, a.note)
                top.addChild(it)
                if len(a.choices) > 1:
                    cb = QComboBox()
                    for k in a.choices:
                        cb.addItem(merge.LABELS[k], k)
                    cb.setCurrentIndex(a.choices.index(a.kind))
                    cb.currentIndexChanged.connect(lambda _i, a=a, cb=cb: setattr(a, "kind", cb.currentData()))
                    self.tree.setItemWidget(it, 1, cb)
                else:
                    it.setText(1, merge.LABELS[a.kind])
            top.setExpanded(title.startswith(("Do decyzji", "Scalane", "Usuwane")))
        c = plan.counts()
        parts = [f"{c.get(merge.UPDATE, 0)} zaktualizowanych", f"{c.get(merge.MERGE, 0)} scalonych",
                 f"{c.get(merge.ADD, 0)} nowych", f"{c.get(merge.KEEP, 0)} zostaje", f"{plan.unchanged} bez zmian"]
        self.review_summary.setText("  ·  ".join(parts))
        self.log(f"Plan: {', '.join(parts)}")
        decide = any(a.needs_attention and a.kind != merge.MERGE for a in plan.actions)
        self.b_apply.setText("Zainstaluj i uruchom EuroScope" if self.start_after else "Zainstaluj")
        self.review.show()
        self.sector_spacer.hide()
        self.sector_status.set("Sprawdź „Do decyzji” i zainstaluj." if decide and self.start_after
                               else f"Paczka gotowa do instalacji: {plan.new_sector}", style.ACCENT)
        if self.start_after and not decide:
            self._apply()

    def _drop_plan(self) -> None:
        self.plan = None
        self.start_after = False
        self.tree.clear()
        self.review.hide()
        self.sector_spacer.show()

    def _apply(self) -> None:
        if not self.plan or not self._es_closed():
            return
        plan, label = self.plan, self.plan_label
        self._set_busy(True, "Instalowanie…")
        self.log(f"Instalacja {label} do {plan.install}")

        def prog(i, n, msg):
            self.progress.setRange(0, max(n, 1))
            self.progress.setValue(i)
            self.progress_text.setText(msg)

        state, package_id = self.state, self.plan_pkg

        def job(progress):
            try:
                sb.create(plan.install, state, f"Przed aktualizacją do {label}", auto=True, only_if_changed=True)
            except OSError:
                pass  # the full backup made by apply_plan is what the update relies on
            return merge.apply_plan(plan, state, progress, package_label=label, package_id=package_id)

        workers.run(job, on_progress=prog, on_done=self._applied,
                    on_fail=lambda m, tb: (self._set_busy(False),
                                           self._error("Instalacja nie powiodła się",
                                                       f"{m}\n\nFolder został przywrócony z kopii zapasowej.", tb)))

    def _applied(self, bk: Path) -> None:
        self._set_busy(False)
        start = self.start_after
        self._drop_plan()
        info = inspect(self.install)
        self.p_installed.set(info.label, info.sector.name if info.sector else "")
        self.sector_status.set(f"Zaktualizowano do AIRAC {info.label}. Kopia poprzedniej wersji: {bk.name}", style.OK)
        self._refresh_buttons()
        self.log(f"Zainstalowano. Kopia: {bk}")
        shutil.rmtree(sub("staging"), ignore_errors=True)
        self.plugin_status = []  # the package may have brought other DLLs
        self.ptable.setRowCount(0)
        if start:
            self._start_euroscope()

    # ================================================================ plugins
    def _check_plugins(self) -> None:
        if not self.install:
            return
        self.b_pcheck.setEnabled(False)
        self.plugin_status_line.set("Sprawdzanie GitHuba…", style.MUTED)
        install, state = self.install, self.state

        def job():
            return [plugins.check(install, state, s) for s in plugins.load_specs()]

        workers.run(job, on_done=self._plugins_checked,
                    on_fail=lambda m, tb: (self.b_pcheck.setEnabled(True),
                                           self.plugin_status_line.set(m, style.BAD), self.log(tb)))

    def _plugins_checked(self, sts: list[plugins.PluginStatus]) -> None:
        self.b_pcheck.setEnabled(not self.busy)
        self.plugin_status = sts
        t = self.ptable
        t.setRowCount(0)
        updates = 0
        for st in sts:
            r = t.rowCount()
            t.insertRow(r)
            box = QCheckBox()
            box.setEnabled(st.update_available)
            # a DLL without a version number may be a newer vACC build – let the user decide
            box.setChecked(st.update_available and st.installed is not None)  # nor install unasked
            box.stateChanged.connect(lambda *_: self.b_pupdate.setEnabled(not self.busy and any(self._checked_plugins())))
            cell = QWidget()
            cl = QHBoxLayout(cell)
            cl.setContentsMargins(10, 0, 0, 0)
            cl.addWidget(box)
            t.setCellWidget(r, 0, cell)
            name = QTableWidgetItem(st.spec.name)
            name.setToolTip(f"github.com/{st.spec.repo}")
            t.setItem(r, 1, name)
            for c, val in ((2, st.installed or ("nieznana" if st.present else "—")), (3, st.latest or "—"),
                           (4, st.published or "")):
                it = QTableWidgetItem(val)
                it.setFont(style.mono(9))
                t.setItem(r, c, it)
            if st.error:
                text, col = st.error, style.BAD
            elif not st.present:
                text, col = ("do zainstalowania" if st.update_available else "nie ma w tym sektorze"), style.MUTED
            elif st.update_available:
                text, col = ("inna wersja niż na GitHubie" if st.installed is None else "dostępna aktualizacja"), style.WARN
                updates += 1
            else:
                text, col = "aktualny", style.OK
            it = QTableWidgetItem(text)
            it.setForeground(QColor(col))
            t.setItem(r, 5, it)
        self.b_pupdate.setEnabled(not self.busy and any(self._checked_plugins()))
        if updates:
            self.plugin_status_line.set(f"Aktualizacje: {updates}", style.WARN)
        else:
            self.plugin_status_line.set("Wszystkie pluginy z GitHuba są aktualne.", style.OK)
        self.log("Pluginy: " + ", ".join(f"{s.spec.name} {s.installed or '?'}→{s.latest or '?'}" for s in sts))

    def _checked_plugins(self) -> list[plugins.PluginStatus]:
        out = []
        for r, st in enumerate(self.plugin_status):
            cell = self.ptable.cellWidget(r, 0)
            box = cell.findChild(QCheckBox) if cell else None
            if box and box.isChecked() and box.isEnabled():
                out.append(st)
        return out

    def _update_plugins(self) -> None:
        sel = self._checked_plugins()
        if not sel or not self._es_closed():
            return
        install, state = self.install, self.state
        self._set_busy(True)
        self.plugin_status_line.set("Instalowanie…", style.MUTED)
        done = [f"{st.spec.name} {st.latest}" for st in sel]

        def ok(_bk):
            self._set_busy(False)
            self.log("Zaktualizowano pluginy: " + ", ".join(done))
            self.plugin_status_line.set("Zaktualizowano: " + ", ".join(done), style.OK)
            self._check_plugins()

        def fail(m, tb):
            self._set_busy(False)
            self.plugin_status_line.set("Aktualizacja nie powiodła się", style.BAD)
            self._error("Aktualizacja pluginu nie powiodła się", m, tb)

        workers.run(plugins.install_updates, install, state, sel, on_done=ok, on_fail=fail)

    # ================================================================ backups
    def _refresh_backups(self) -> None:
        self._backups = backup.list_backups(self.install) if self.install else []
        self._copies = sb.list_copies(self.install) if self.install else []

        def fill(table: QTableWidget, rows: list[tuple[str, ...]], mono: set[int]) -> None:
            table.setRowCount(0)
            for r, row in enumerate(rows):
                table.insertRow(r)
                for c, val in enumerate(row):
                    it = QTableWidgetItem(val)
                    if c in mono:
                        it.setFont(style.mono(9))
                    table.setItem(r, c, it)

        fill(self.stable, [(f"{c.created:%Y-%m-%d %H:%M}", c.reason, c.airac, str(c.files), _size(c.size))
                           for c in self._copies], {0, 2, 3, 4})
        fill(self.btable, [(f"{b.created:%Y-%m-%d %H:%M}", b.reason, _size(b.size)) for b in self._backups], {0, 2})

    # ---------------------------------------------------------------- settings
    def _auto_copy(self) -> None:
        """Keeps the user's settings whenever they changed since the last copy."""
        def ok(path):
            if path:
                self.log(f"Kopia ustawień: {path}")
                if self.pages.currentIndex() == 2:
                    self._refresh_backups()

        workers.run(sb.create, self.install, self.state, "Automatyczna", auto=True, only_if_changed=True,
                    on_done=ok, on_fail=lambda m, tb: self.log(f"Nie udało się zrobić kopii ustawień: {m}"))

    def _copy_settings(self) -> None:
        if not self.install:
            return

        def ok(path):
            self._set_busy(False)
            self._refresh_backups()
            if path:
                self.log(f"Kopia ustawień: {path}")
                self.backup_status.set("Zrobiono kopię ustawień.", style.OK)
            else:
                self.backup_status.set("Nie ma jeszcze własnych ustawień do skopiowania.", style.MUTED)

        self._set_busy(True, "Tworzenie kopii ustawień…")
        workers.run(sb.create, self.install, self.state, "Ręczna", on_done=ok,
                    on_fail=lambda m, tb: (self._set_busy(False), self._error("Kopia nie powiodła się", m, tb)))

    def _export_settings(self) -> None:
        if not self.install:
            return
        box = QMessageBox(QMessageBox.Question, "Eksport ustawień", "Dla kogo jest ten plik?", parent=self)
        box.setInformativeText("Dla mnie: z kodem Hoppie, tokenami pluginów i numerem CID.\n"
                               "Dla kogoś: bez żadnych danych prywatnych.\n\n"
                               "Hasło VATSIM nigdy nie trafia do pliku.")
        mine = box.addButton("Dla mnie", QMessageBox.AcceptRole)
        other = box.addButton("Dla kogoś", QMessageBox.AcceptRole)
        box.addButton("Anuluj", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() not in (mine, other):
            return
        private = box.clickedButton() is mine
        name = f"{FIR}-ustawienia-{'moje' if private else 'publiczne'}-{datetime.now():%Y-%m-%d}.zip"
        f, _ = QFileDialog.getSaveFileName(self, "Eksport ustawień", str(Path.home() / "Documents" / name),
                                           "Kopia ustawień (*.zip)")
        if not f:
            return
        install, state = self.install, self.state

        def ok(path):
            self._set_busy(False)
            self.log(f"Wyeksportowano ustawienia: {path}")
            self.backup_status.set(f"Zapisano {path}", style.OK)

        self._set_busy(True, "Zapisywanie ustawień…")
        workers.run(lambda: sb.write_copy(sb.read_settings(install, state, private), Path(f), "Eksport"), on_done=ok,
                    on_fail=lambda m, tb: (self._set_busy(False), self._error("Eksport nie powiódł się", m, tb)))

    def _import_settings(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Kopia ustawień", str(Path.home() / "Documents"),
                                           "Kopia ustawień (*.zip)")
        if f:
            self._review_settings(Path(f), Path(f).name)

    def _restore_settings(self) -> None:
        rows = self.stable.selectionModel().selectedRows()
        if not rows:
            QMessageBox.information(self, "Przywracanie", "Zaznacz kopię na liście.")
            return
        c = self._copies[rows[0].row()]
        self._review_settings(c.path, f"{c.created:%Y-%m-%d %H:%M}")

    def _review_settings(self, path: Path, label: str) -> None:
        """Compares the copy with the folder and lets the user pick what to put back."""
        if not self.install or self.busy:
            return
        install, state = self.install, self.state

        def compare():
            c = sb.read_copy(path)
            return c.meta.get("airac", ""), sb.plan_restore(c, install, state)

        def compared(res):
            self._set_busy(False)
            airac, items = res
            if all(i.status == sb.SAME for i in items):
                QMessageBox.information(self, "Przywracanie", "Ustawienia są takie same jak w tej kopii.")
                return
            d = RestoreDialog(f"Kopia: {label}  ·  AIRAC {airac}", items, self)
            if d.exec() and self._es_closed():
                self._put_back(d.selected(), label)

        self._set_busy(True, "Porównywanie ustawień…")
        workers.run(compare, on_done=compared,
                    on_fail=lambda m, tb: (self._set_busy(False), self._error("Nie można wczytać kopii", m, tb)))

    def _put_back(self, items: list[sb.Item], label: str) -> None:
        install = self.install

        def ok(bk):
            self._set_busy(False)
            self._drop_plan()  # was compared with the previous settings
            self._refresh_backups()
            self.log(f"Przywrócono ustawienia z {label}: {', '.join(i.rel for i in items)}. Kopia folderu: {bk}")
            self.backup_status.set(f"Przywrócono ustawienia ({len(items)}).", style.OK)

        self._set_busy(True, "Przywracanie ustawień…")
        workers.run(sb.apply_restore, items, install, label, on_done=ok,
                    on_fail=lambda m, tb: (self._set_busy(False),
                                           self._error("Przywracanie nie powiodło się",
                                                       f"{m}\n\nFolder został przywrócony z kopii zapasowej.", tb)))

    # ---------------------------------------------------------------- whole folder
    def _backup_now(self) -> None:
        if not self.install:
            return

        def ok(p):
            self._set_busy(False)
            self.log(f"Kopia: {p}")
            self._refresh_backups()
            self.backup_status.set("Zrobiono kopię folderu.", style.OK)

        self._set_busy(True, "Tworzenie kopii folderu…")
        workers.run(backup.create, self.install, "Ręczna", on_done=ok,
                    on_fail=lambda m, tb: (self._set_busy(False), self._error("Kopia nie powiodła się", m, tb)))

    def _restore(self) -> None:
        rows = self.btable.selectionModel().selectedRows()
        if not rows or not self.install:
            QMessageBox.information(self, "Przywracanie", "Zaznacz kopię na liście.")
            return
        b = self._backups[rows[0].row()]
        if QMessageBox.question(
                self, "Przywrócić cały folder?",
                f"Folder {self.install} wróci do stanu z {b.created:%Y-%m-%d %H:%M}, razem z sektorem i pluginami.\n"
                "Obecny stan zapiszemy najpierw jako osobną kopię.") != QMessageBox.Yes:
            return
        if not self._es_closed():
            return
        install = self.install

        def job():
            backup.create(install, f"Przed przywróceniem kopii z {b.created:%Y-%m-%d %H:%M}", protect=b.path)
            backup.restore(b.path, install)

        def ok(_):
            self._set_busy(False)
            self.log(f"Przywrócono kopię {b.path.name}")
            self.plugin_status = []
            self.ptable.setRowCount(0)
            self._drop_plan()
            self._refresh_backups()
            self._load_install()
            self.backup_status.set("Przywrócono cały folder.", style.OK)

        self._set_busy(True, "Przywracanie folderu…")
        workers.run(job, on_done=ok,
                    on_fail=lambda m, tb: (self._set_busy(False),
                                           self._error("Przywracanie nie powiodło się", m, tb)))

    def closeEvent(self, e):
        if self.busy:
            if QMessageBox.question(self, "Trwa operacja", "Przerwać i zamknąć?") != QMessageBox.Yes:
                e.ignore()
                return
            self.downloader.cancel()
        super().closeEvent(e)
