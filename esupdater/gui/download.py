"""Downloads the full package from files.aero-nav.com.

The site needs a VATSIM SSO (+ Navigraph) login. It happens on VATSIM's own page, in an embedded
browser with a persistent profile. Like a browser's password manager, the app can remember what
the user typed there (see credentials.py) and fill the form in next time.

What happens after "download" is clicked:

    AeroNav page: logged in?  yes -> download
                              no  -> open the login page, still unseen
        VATSIM session still alive -> it redirects back by itself
        login form, saved login    -> filled in and submitted, once
        anything else              -> the window opens and the user takes over
                                      (first login, wrong password, 2FA, Cloudflare check, consent)
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
                               QWidget)

from .. import credentials
from ..aeronav import FIND_LINK_JS
from ..credentials import Login
from ..paths import AERONAV_LOGIN_URL, AERONAV_URL, app_data, sub
from ..state import State
from . import style
from .browser import Browser


@dataclass(frozen=True)
class Site:
    """Addresses of the login flow (replaced by a local stand-in in the tests)."""
    files_url: str = AERONAV_URL
    login_url: str = AERONAV_LOGIN_URL
    # the only site where a password is ever read or filled in
    sso: str = "https://auth.vatsim.net"
    # being sent back here after the form was submitted means the login was accepted
    home: tuple[str, ...] = ("https://files.aero-nav.com", "https://users.aero-nav.com")


def _origin(url: str) -> str:
    u = QUrl(url)
    return f"{u.scheme()}://{u.authority()}"


# ---------------------------------------------------------------- scripts for the login page
_FIELDS_JS = r"""
function esuFields() {
  if (location.origin !== __ORIGIN__) return null;
  var pw = document.querySelectorAll('input[type=password]');
  var form = pw.length === 1 && pw[0].form;
  if (!form || new URL(form.getAttribute('action') || '', location.href).origin !== location.origin) return null;
  var user = form.querySelector('input[autocomplete~=username]')
          || form.querySelector('input[type=text], input[type=email], input[type=number], input:not([type])');
  return user ? {form: form, user: user, pw: pw[0]} : null;
}
"""

# Added to every page before its own scripts; does nothing except on VATSIM's login site.
_CAPTURE_JS = r"""
(function () {
  if (location.origin !== __ORIGIN__ || window.top !== window) return;
  __FIELDS__
  document.addEventListener('submit', function (e) {
    var f = esuFields();
    if (f && e.target === f.form && f.user.value && f.pw.value)
      window.chrome.webview.postMessage(JSON.stringify([f.user.value, f.pw.value]));
  }, true);
})();
"""

_HAS_FORM_JS = "(function(){ __FIELDS__ return !!esuFields(); })()"

_FILL_JS = r"""
(function (user, password, submit) {
  __FIELDS__
  var f = esuFields();
  if (!f) return false;
  function put(el, value) {
    el.value = value;
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
  }
  put(f.user, user);
  put(f.pw, password);
  if (submit) f.form.requestSubmit(f.form.querySelector('button[type=submit], input[type=submit]'));
  return true;
})(__ARGS__)
"""


def _js(source: str, site: Site) -> str:
    return source.replace("__FIELDS__", _FIELDS_JS).replace("__ORIGIN__", json.dumps(site.sso))


def _fill_js(site: Site, user: str, password: str, submit: bool) -> str:
    return _js(_FILL_JS, site).replace("__ARGS__", ", ".join(json.dumps(a) for a in (user, password, submit)))


class LoginDialog(QDialog):
    closing = Signal()  # still alive: closing a window destroys it together with a browser inside
    HINT = "Zaloguj się kontem VATSIM. Okno zamknie się samo."

    def __init__(self, remember: bool, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Logowanie VATSIM")
        self.resize(980, 760)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QWidget(objectName="panel")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(14, 10, 14, 10)
        bl.setSpacing(18)
        self.message = QLabel(self.HINT)
        self.message.setWordWrap(True)
        bl.addWidget(self.message, 1)
        self.remember = QCheckBox("Zapamiętaj login i hasło")
        self.remember.setToolTip("Zapis w Menedżerze poświadczeń Windows, tylko na tym koncie i komputerze")
        self.remember.setChecked(remember)
        bl.addWidget(self.remember)
        cancel = QPushButton("Anuluj")
        cancel.setAutoDefault(False)  # Enter belongs to the login form
        cancel.clicked.connect(self.reject)
        bl.addWidget(cancel)
        lay.addWidget(bar)
        self.view = QWidget()  # the browser is put in here
        lay.addWidget(self.view, 1)

    def done(self, result: int) -> None:
        self.closing.emit()
        super().done(result)

    def warn(self, text: str) -> None:
        self.message.setText(text)
        self.message.setStyleSheet(f"color:{style.BAD}; font-weight:600;")


class AeroNavDownloader(QObject):
    status = Signal(str)
    progress = Signal(int, int)       # received, total (bytes)
    finished = Signal(str)            # path to the zip
    failed = Signal(str)
    account_changed = Signal()        # a login was remembered or forgotten

    # How long a login may go on unseen before the window opens (ms). Until VATSIM's form shows up
    # it takes 6-21 s, mostly Cloudflare's check. Without a saved login the user has to act anyway,
    # so that wait only covers a VATSIM session that is still alive and redirects straight back.
    WAIT_SAVED_LOGIN = 30_000
    WAIT_LOGIN = 4_000
    WAIT_OTHER_PAGE = 4_000

    IDLE, FILES, LOGIN, DOWNLOAD = range(4)

    def __init__(self, parent_widget: QWidget, state: State, site: Site = Site()):
        super().__init__(parent_widget)
        self._parent = parent_widget
        self.state = state
        self.site = site
        self._phase = self.IDLE
        self._tries = 0
        self._saved: Login | None = None   # remembered login, until it has been used
        self._sent_saved = False           # it was submitted for the user, no answer yet
        self._typed: Login | None = None   # submitted by the user, not yet accepted by VATSIM
        self._interactive = True
        self.dialog: LoginDialog | None = None

        self.browser = Browser(sub("edge"), _js(_CAPTURE_JS, site), sub("downloads"), self)
        self.browser.loaded.connect(self._loaded)
        self.browser.moved.connect(self._moved)
        self.browser.message.connect(self._posted)
        self.browser.failed.connect(self._fail)
        self.browser.progress.connect(self.progress)
        self.browser.downloaded.connect(self._downloaded)
        self.browser.download_failed.connect(lambda why: self._fail(f"Pobieranie nie powiodło się: {why}"))

        self._reveal = QTimer(self)
        self._reveal.setSingleShot(True)
        self._reveal.timeout.connect(self._show_dialog)

    # ------------------------------------------------------------------ control
    def start(self, interactive: bool = True) -> None:
        """interactive=False: never open a window, fail instead (background check)."""
        if self._phase != self.IDLE:
            return
        self._interactive = interactive
        self._phase = self.FILES
        self._tries = 0
        self._saved, self._sent_saved, self._typed = None, False, None
        self.status.emit("Łączenie z AeroNav…")
        self.browser.load(self.site.files_url)

    def cancel(self) -> None:
        if self._phase != self.IDLE:
            self._reset()
            self.browser.stop()

    def shutdown(self) -> None:
        self.cancel()
        self.browser.close()

    def clear_login(self) -> None:
        """Logs out of AeroNav, VATSIM and Navigraph."""
        if not self.browser.clear_cookies():
            shutil.rmtree(app_data() / "edge", ignore_errors=True)

    def _reset(self) -> None:
        self._phase = self.IDLE
        self._saved = self._typed = None
        self._sent_saved = False
        self._reveal.stop()
        self._close_dialog()

    def _fail(self, msg: str) -> None:
        if self._phase == self.IDLE:
            return
        self._reset()
        self.browser.stop()
        self.failed.emit(msg)

    # ------------------------------------------------------------------ page events
    def _on_files_page(self) -> bool:
        u, want = QUrl(self.browser.url()), QUrl(self.site.files_url)
        return (u.authority() == want.authority()
                and u.path().rstrip("/").upper() == want.path().rstrip("/").upper())

    def _loaded(self, result: str) -> None:
        if self._phase == self.FILES:
            if result == "ok" and self._on_files_page():
                self._find_link()
            elif result != "ok":
                self._fail("Nie udało się otworzyć files.aero-nav.com – sprawdź połączenie.")
        elif self._phase == self.LOGIN:
            if result == "offline":
                self._fail("Strona logowania nie odpowiada – sprawdź połączenie.")
            elif self._on_files_page():
                self._find_link()
            elif _origin(self.browser.url()) == self.site.sso:
                # also for "http": Cloudflare's check is served as an HTTP error
                self.browser.js(_js(_HAS_FORM_JS, self.site),
                                lambda form: self._vatsim_page(bool(form), result == "ok"))
            else:
                self._wait_or_show()

    def _moved(self, url: str) -> None:
        if self._phase == self.LOGIN and (self._typed or self._sent_saved) and _origin(url) in self.site.home:
            self._accepted()

    def _posted(self, url: str, text: str) -> None:
        """What the user submitted in VATSIM's login form. Other sites could post too: ignored."""
        if self._phase == self.LOGIN and not self._sent_saved and _origin(url) == self.site.sso:
            user, password = json.loads(text)
            self._typed = Login(user.strip(), password)

    # ------------------------------------------------------------------ login
    def _begin_login(self) -> None:
        if self._phase == self.LOGIN:
            # back on AeroNav, but it still says "log in": let the user see what is going on
            self._show_dialog()
            return
        self._phase = self.LOGIN
        self._saved = credentials.load()
        self.status.emit("Logowanie zapamiętanym kontem VATSIM…" if self._saved else "Logowanie do VATSIM…")
        self._reveal.start(self.WAIT_SAVED_LOGIN if self._saved else self.WAIT_LOGIN)
        self.browser.load(self.site.login_url)

    def _vatsim_page(self, has_form: bool, ok: bool) -> None:
        if self._phase != self.LOGIN:
            return
        if not has_form:
            if ok:  # 2FA, consent, a notice...
                self._wait_or_show()
            elif self.dialog is None:  # a Cloudflare check usually passes by itself: full wait
                self.status.emit("Cloudflare sprawdza przeglądarkę…")
        elif self._saved and not self._sent_saved and not self.state.data.get("login_rejected"):
            self._sent_saved = True
            if self.dialog is None:
                self._reveal.start(self.WAIT_SAVED_LOGIN)
            self._fill(self._saved, submit=True)
        else:
            self._typed = None  # first look at the form, or the user mistyped the password
            if self._sent_saved:
                # The remembered login brought the form back. It is not sent by itself again
                # (repeated wrong passwords could lock the account) until a login succeeds, but it
                # stays filled in: the user can correct it, or just retry if VATSIM had a hiccup.
                self._sent_saved = False
                self._remember_flag("login_rejected", True)
                self.status.emit("VATSIM nie przyjął zapamiętanego hasła.")
            self._show_dialog()
            if self._saved and self.dialog:
                if self.state.data.get("login_rejected"):
                    self.dialog.warn("VATSIM nie przyjął zapamiętanego hasła. Popraw je i zaloguj się.")
                self._fill(self._saved, submit=False)
                self._saved = None  # once; afterwards the fields are the user's

    def _fill(self, login: Login, submit: bool) -> None:
        self.browser.js(_fill_js(self.site, login.user, login.password, submit))

    def _accepted(self) -> None:
        typed, self._typed, self._sent_saved = self._typed, None, False
        self._remember_flag("login_rejected", False)
        if typed is None:
            return  # the remembered login did its job
        if self.dialog is not None and self.dialog.remember.isChecked():
            try:
                credentials.save(typed)
                self.status.emit("Zapamiętano logowanie VATSIM.")
            except (OSError, ValueError) as e:
                self.status.emit(f"Nie udało się zapamiętać logowania: {e}")
            self.account_changed.emit()
        else:
            self.forget()

    def forget(self) -> bool:
        """Deletes the remembered login. False if Windows refused."""
        try:
            credentials.delete()
        except OSError as e:
            self.status.emit(f"Nie udało się usunąć zapamiętanego logowania: {e}")
            return False
        self._remember_flag("login_rejected", False)
        self.account_changed.emit()
        return True

    def _wait_or_show(self) -> None:
        """A page we don't know: maybe just a redirect, maybe it waits for the user."""
        if self.dialog is None:
            self._reveal.start(self.WAIT_OTHER_PAGE)

    def _show_dialog(self) -> None:
        self._reveal.stop()
        if not self._interactive:
            self._fail("Potrzebne logowanie w oknie aplikacji.")
        elif self.dialog is None and self._phase == self.LOGIN:
            self.status.emit("Wymagane logowanie przez VATSIM…")
            self.dialog = LoginDialog(self.state.data.get("remember_login", True), self._parent)
            self.dialog.closing.connect(lambda: self.browser.show_in(None))
            self.dialog.rejected.connect(lambda: self._fail("Logowanie przerwane."))
            self.dialog.remember.toggled.connect(lambda on: self._remember_flag("remember_login", on))
            self.dialog.setWindowModality(Qt.ApplicationModal)
            self.dialog.show()
            self.browser.show_in(self.dialog.view)

    def _remember_flag(self, name: str, value: bool) -> None:
        if self.state.data.get(name) != value:
            self.state.data[name] = value
            self.state.save()

    def _close_dialog(self) -> None:
        if self.dialog is not None:
            d, self.dialog = self.dialog, None
            d.rejected.disconnect()
            d.done(QDialog.Accepted)
            d.deleteLater()

    # ------------------------------------------------------------------ download
    def _find_link(self) -> None:
        self.browser.js(FIND_LINK_JS, self._link_found)

    def _link_found(self, result) -> None:
        if self._phase not in (self.FILES, self.LOGIN):
            return
        result = result or ""
        if result.startswith("http"):
            self._reveal.stop()
            self._close_dialog()
            self._phase = self.DOWNLOAD
            self.status.emit("Pobieranie paczki…")
            self.browser.load(result)
        elif result == "LOGIN":
            self._begin_login()
        elif self._tries < 4:
            self._tries += 1
            QTimer.singleShot(1200, lambda: self._phase in (self.FILES, self.LOGIN) and
                              self._on_files_page() and self._find_link())
        else:
            self._phase = self.LOGIN
            self._show_dialog()  # let the user see what the page says

    def _downloaded(self, path: str) -> None:
        if self._phase == self.DOWNLOAD:
            self._reset()
            self.finished.emit(path)
