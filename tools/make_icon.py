"""Renders the app icon to build/app.ico (used by PyInstaller)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PySide6.QtGui import QGuiApplication  # noqa: E402

app = QGuiApplication([])
from esupdater.gui.style import app_icon  # noqa: E402

out = Path(__file__).resolve().parent.parent / "build" / "app.ico"
out.parent.mkdir(exist_ok=True)
app_icon().pixmap(256, 256).save(str(out), "ICO")
print(out)
