"""Lets the user pick which files of a settings copy to put back."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from .. import settings_backup as sb

_STATUS = {sb.NEW: "Nowy", sb.CHANGED: "Zmieni się"}
_ORDER = ("Profile", "Widoki", "Listy i okna", "Pluginy", "Inne")


class RestoreDialog(QDialog):
    def __init__(self, title: str, items: list[sb.Item], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Przywracanie ustawień")
        self.resize(760, 520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(12)
        head = QLabel(title)
        head.setObjectName("sectionTitle")
        lay.addWidget(head)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Plik", "Stan", "Uwagi"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Interactive)
        self.tree.setColumnWidth(0, 400)
        self.tree.setColumnWidth(1, 100)
        lay.addWidget(self.tree, 1)

        todo = [i for i in items if i.status != sb.SAME]
        for cat in _ORDER:
            group = [i for i in todo if sb.category(i.rel) == cat]
            if not group:
                continue
            top = QTreeWidgetItem([f"{cat}  ({len(group)})"])
            f = top.font(0)
            f.setBold(True)
            top.setFont(0, f)
            top.setFlags(top.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
            self.tree.addTopLevelItem(top)
            for i in group:
                it = QTreeWidgetItem([i.rel, _STATUS[i.status], i.note])
                it.setToolTip(0, i.rel)
                it.setToolTip(2, i.note)
                it.setData(0, Qt.UserRole, i)
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Checked)
                top.addChild(it)
            top.setExpanded(True)
        self.tree.itemChanged.connect(lambda *_: self._update())

        row = QHBoxLayout()
        same = QLabel(f"{len(items) - len(todo)} bez zmian" if len(todo) < len(items) else "")
        same.setObjectName("muted")
        row.addWidget(same)
        row.addStretch(1)
        cancel = QPushButton("Anuluj")
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton()
        self.ok.setObjectName("primary")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self._update()

    def selected(self) -> list[sb.Item]:
        out = []
        for t in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(t)
            for c in range(top.childCount()):
                if top.child(c).checkState(0) == Qt.Checked:
                    out.append(top.child(c).data(0, Qt.UserRole))
        return out

    def _update(self) -> None:
        n = len(self.selected())
        self.ok.setText(f"Przywróć ({n})")
        self.ok.setEnabled(n > 0)
