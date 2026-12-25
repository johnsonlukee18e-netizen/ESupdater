"""An embedded web page rendered by Microsoft Edge WebView2, the engine that is part of Windows.

Thin wrapper around the .NET WebView2 classes (via pythonnet) with Qt signals. The page can run
unseen; show_in() puts it into a widget. Everything happens on the GUI thread.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QWidget

from ..paths import resource

_net = None


def _load_net():
    """The .NET side, loaded on first use (it takes a moment)."""
    global _net
    if _net is None:
        import ctypes

        import pythonnet

        pythonnet.load("netfx")
        import clr

        lib = resource("vendor") / "webview2"
        ctypes.WinDLL(str(lib / "WebView2Loader.dll"))  # so that the SDK finds it by name
        clr.AddReference(str(lib / "Microsoft.Web.WebView2.Core.dll"))
        clr.AddReference("System.Drawing")
        import Microsoft.Web.WebView2.Core as core
        import System
        from System.Drawing import Rectangle

        _net = core, System.IntPtr, Rectangle
    return _net


def _later(fn: Callable, *args) -> None:
    """WebView2 must not be re-entered from its own event handlers."""
    QTimer.singleShot(0, lambda: fn(*args))


def _await(task, done: Callable, failed: Callable[[str], None] = lambda msg: None) -> None:
    if not task.IsCompleted:
        QTimer.singleShot(15, lambda: _await(task, done, failed))
    elif task.IsFaulted or task.IsCanceled:
        failed(str(task.Exception.InnerException.Message) if task.Exception else "cancelled")
    else:
        done(task.Result)


class Browser(QObject):
    loaded = Signal(str)              # "ok", "http" (an error page of the site) or "offline"
    moved = Signal(str)               # new address
    message = Signal(str, str)        # address of the page, text it posted
    failed = Signal(str)              # the engine could not be started
    progress = Signal(int, int)       # download: received, total (bytes, 0 if unknown)
    downloaded = Signal(str)          # path of the finished file
    download_failed = Signal(str)

    def __init__(self, data: Path, script: str, download_dir: Path, parent: QObject | None = None):
        super().__init__(parent)
        self._data, self._script, self._dir = data, script, download_dir
        self._home = QWidget()        # never shown; owns the page while it runs unseen
        self._home.setAttribute(Qt.WA_NativeWindow)
        self._box: QWidget | None = None
        self._ctl = self._core = self._op = None
        self._starting = False
        self._next: str | None = None

    # ------------------------------------------------------------------ start
    def _start(self) -> None:
        self._starting = True

        def fail(msg: str) -> None:
            self._starting = False
            self.failed.emit("Nie udało się uruchomić przeglądarki. Potrzebny jest składnik Windows "
                             f"„Microsoft Edge WebView2 Runtime”.\n\n{msg}")

        try:
            core, IntPtr, _ = _load_net()
            task = core.CoreWebView2Environment.CreateAsync(None, str(self._data), None)
        except Exception as e:  # .NET exceptions arrive as Python ones
            fail(str(e).splitlines()[0])
            return
        _await(task, lambda env: _await(env.CreateCoreWebView2ControllerAsync(IntPtr(int(self._home.winId()))),
                                        self._ready, fail), fail)

    def _ready(self, ctl) -> None:
        self._ctl, self._core = ctl, ctl.CoreWebView2
        c, s = self._core, self._core.Settings
        s.AreDevToolsEnabled = s.IsStatusBarEnabled = False
        s.IsPasswordAutosaveEnabled = s.IsGeneralAutofillEnabled = False
        c.NavigationCompleted += self._completed
        c.SourceChanged += lambda _s, _a: _later(self.moved.emit, str(c.Source))
        c.WebMessageReceived += self._posted
        c.NewWindowRequested += self._popup
        c.DownloadStarting += self._downloading
        c.ProcessFailed += self._crashed
        self._layout()
        _await(c.AddScriptToExecuteOnDocumentCreatedAsync(self._script), lambda _id: self._go())

    def _go(self) -> None:
        self._starting = False
        if self._next and self._core:
            url, self._next = self._next, None
            self._core.Navigate(url)

    # ------------------------------------------------------------------ use
    def load(self, url: str) -> None:
        self._next = url
        if self._core and not self._starting:
            self._go()
        elif not self._starting:
            self._start()

    def stop(self) -> None:
        self._next = None
        if self._core:
            self._core.Stop()
        if self._op:
            self._op.Cancel()

    def url(self) -> str:
        return str(self._core.Source) if self._core else ""

    def title(self) -> str:
        return str(self._core.DocumentTitle) if self._core else ""

    def js(self, source: str, done: Callable = lambda result: None) -> None:
        if self._core:
            _await(self._core.ExecuteScriptAsync(source), lambda r: done(json.loads(r) if r else None),
                   lambda _msg: done(None))

    def clear_cookies(self) -> bool:
        """False if the engine is not running (then the data folder can simply be deleted)."""
        if self._core:
            self._core.CookieManager.DeleteAllCookies()
        return self._core is not None

    def show_in(self, box: QWidget | None) -> None:
        """None: carry on unseen."""
        if self._box:
            self._box.removeEventFilter(self)
        self._box = box
        if box:
            box.setAttribute(Qt.WA_DontCreateNativeAncestors)
            box.setAttribute(Qt.WA_NativeWindow)
            box.installEventFilter(self)
        self._layout()

    def _layout(self) -> None:
        if not self._ctl:
            return
        core, IntPtr, Rectangle = _load_net()
        w = self._box or self._home
        self._ctl.ParentWindow = IntPtr(int(w.winId()))
        k = w.devicePixelRatioF()
        size = (round(w.width() * k), round(w.height() * k)) if self._box else (1000, 720)
        self._ctl.Bounds = Rectangle(0, 0, *size)
        self._ctl.IsVisible = self._box is not None
        if self._box:
            self._ctl.MoveFocus(core.CoreWebView2MoveFocusReason.Programmatic)

    def eventFilter(self, obj, ev) -> bool:
        if obj is self._box and ev.type() in (QEvent.Resize, QEvent.Show):
            self._layout()
        return False

    def close(self) -> None:
        self.show_in(None)
        if self._ctl:
            self._ctl.Close()
        self._ctl = self._core = self._op = None

    # ------------------------------------------------------------------ events from WebView2
    def _crashed(self, _s, a) -> None:
        if a.ProcessFailedKind == _load_net()[0].CoreWebView2ProcessFailedKind.BrowserProcessExited:
            self._ctl = self._core = self._op = None  # started anew by the next load()
            _later(self.failed.emit, "Przeglądarka przestała działać. Spróbuj ponownie.")

    def _completed(self, _s, a) -> None:
        S = _load_net()[0].CoreWebView2WebErrorStatus
        e = a.WebErrorStatus
        if a.IsSuccess:
            _later(self.loaded.emit, "ok")
        elif e in (S.ConnectionAborted, S.OperationCanceled):  # turned into a download, or stop()
            pass
        # checked first: after a redirect HttpStatusCode is that of the previous, working site
        elif int(a.HttpStatusCode) == 0 or e in (S.HostNameNotResolved, S.ServerUnreachable, S.Timeout, S.CannotConnect,
                                                 S.ConnectionReset, S.Disconnected):
            _later(self.loaded.emit, "offline")
        else:
            _later(self.loaded.emit, "http")

    def _posted(self, _s, a) -> None:
        _later(self.message.emit, str(a.Source), str(a.TryGetWebMessageAsString()))

    def _popup(self, _s, a) -> None:  # SSO popups open in the same view
        a.Handled = True
        _later(self.load, str(a.Uri))

    def _downloading(self, _s, a) -> None:
        a.Handled = True  # no download bar
        op = self._op = a.DownloadOperation
        name, part = Path(str(a.ResultFilePath)).name, self._dir / "incoming.part"
        part.unlink(missing_ok=True)
        a.ResultFilePath = str(part)
        State = _load_net()[0].CoreWebView2DownloadState

        def size(_s=None, _a=None) -> None:
            _later(self.progress.emit, int(op.BytesReceived), int(op.TotalBytesToReceive or 0))

        def state(_s, _a) -> None:
            if op.State == State.Completed:
                _later(finish)
            elif op.State == State.Interrupted:
                self._op = None
                _later(self.download_failed.emit, str(op.InterruptReason))

        def finish() -> None:
            self._op = None
            try:
                for old in self._dir.iterdir():  # keep only the newest package
                    if old != part:
                        old.unlink()
                part.replace(self._dir / name)
            except OSError as e:
                self.download_failed.emit(str(e))
            else:
                self.downloaded.emit(str(self._dir / name))

        op.BytesReceivedChanged += size
        op.StateChanged += state
