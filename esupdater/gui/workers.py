"""Run blocking work off the UI thread."""
from __future__ import annotations

import traceback
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str, str)
    progress = Signal(int, int, str)


class Task(QRunnable):
    def __init__(self, fn: Callable, *args, with_progress: bool = False, **kw):
        super().__init__()
        self.fn, self.args, self.kw = fn, args, kw
        self.signals = _Signals()
        if with_progress:
            self.kw["progress"] = lambda i, n, m: self.signals.progress.emit(i, n, m)

    def run(self):
        try:
            res = self.fn(*self.args, **self.kw)
        except Exception as e:  # reported in the UI
            self.signals.failed.emit(str(e) or e.__class__.__name__, traceback.format_exc())
        else:
            self.signals.done.emit(res)


_keep: set[Task] = set()


def run(fn: Callable, *args, on_done=None, on_fail=None, on_progress=None, **kw) -> Task:
    t = Task(fn, *args, with_progress=on_progress is not None, **kw)
    t.setAutoDelete(False)
    _keep.add(t)
    if on_done:
        t.signals.done.connect(on_done)
    if on_fail:
        t.signals.failed.connect(on_fail)
    if on_progress:
        t.signals.progress.connect(on_progress)
    t.signals.done.connect(lambda *_: _keep.discard(t))
    t.signals.failed.connect(lambda *_: _keep.discard(t))
    QThreadPool.globalInstance().start(t)
    return t
