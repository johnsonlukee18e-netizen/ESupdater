"""The daily background check, as a task in the Windows Task Scheduler (this user only, no admin)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

from .paths import app_data

TASK = "ESUpdater - nowy AIRAC"
TIME = "18:00:00"

_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Sprawdza raz dziennie, czy jest nowy sektor, i pobiera go w tle.</Description></RegistrationInfo>
  <Triggers><CalendarTrigger><StartBoundary>2026-01-01T{time}</StartBoundary>
    <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{user}</UserId><LogonType>InteractiveToken</LogonType>
    <RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable><RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <ExecutionTimeLimit>PT12H</ExecutionTimeLimit></Settings>
  <Actions Context="Author"><Exec><Command>{exe}</Command><Arguments>{args}</Arguments></Exec></Actions>
</Task>"""


def command(*args: str) -> list[str]:
    """How to start this program again."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, str(Path(__file__).resolve().parent.parent / "main.py"), *args]


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["schtasks", *args], capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)


def enable(task: str = TASK) -> None:
    exe, *args = command("--check")
    user = f"{os.environ.get('USERDOMAIN', '.')}\\{os.environ['USERNAME']}"
    f = app_data() / "task.xml"
    f.write_text(_XML.format(time=TIME, user=escape(user), exe=escape(exe), args=escape(subprocess.list2cmdline(args))),
                 "utf-16")
    try:
        r = _schtasks("/Create", "/F", "/TN", task, "/XML", str(f))
    finally:
        f.unlink(missing_ok=True)
    if r.returncode:
        raise OSError(r.stderr.decode("mbcs", "replace").strip() or "Harmonogram zadań odmówił")


def disable(task: str = TASK) -> None:
    if enabled(task):
        r = _schtasks("/Delete", "/F", "/TN", task)
        if r.returncode:
            raise OSError(r.stderr.decode("mbcs", "replace").strip())


def enabled(task: str = TASK) -> bool:
    return _schtasks("/Query", "/TN", task).returncode == 0
