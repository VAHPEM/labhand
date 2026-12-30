"""A Qt 6 window with the log of log_app.py: python3 qt_app.py LOG.jsonl TITLE [source] [opens], where it means the same."""
import json
import sys
import time

from PyQt6.QtCore import QMimeData, Qt
from PyQt6.QtGui import QDrag
from PyQt6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

PATH, TITLE, WHAT = sys.argv[1], sys.argv[2], sys.argv[3:]
log, opened = open(PATH, "a", buffering=1, encoding="utf-8"), []


def note(what, *more):
    log.write(json.dumps([time.monotonic(), what, *more]) + "\n")


class Takes(QWidget):
    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)

    def dragEnterEvent(self, e):
        e.acceptProposedAction()

    def dropEvent(self, e):
        e.acceptProposedAction()
        note("dropped")


def own():
    if "opens" in WHAT and not opened:
        opened.append(Takes())
        opened[0].setWindowTitle(TITLE + " own")
        opened[0].resize(1100, 700)
        opened[0].show()
        note("own")


class Area(QWidget):
    def mousePressEvent(self, e):
        self.start, self.dragged = e.position(), False
        note("press", 1, 1)

    def mouseReleaseEvent(self, e):
        note("release")

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.MouseButton.LeftButton and not self.dragged:
            if "source" in WHAT:
                self.dragged, drag, data = True, QDrag(self), QMimeData()
                data.setText("dragged")
                drag.setMimeData(data)
                note("taken")
                own()
                drag.exec(Qt.DropAction.CopyAction)
            else:
                d = e.position() - self.start
                note("drag", d.x(), d.y())
                own()


app = QApplication(sys.argv[:1])
win = QWidget()
win.setWindowTitle(TITLE)
win.resize(500, 400)
field = QLineEdit()
field.setAccessibleName("Field")
box = QVBoxLayout(win)
box.addWidget(field)
box.addWidget(Area(), 1)
win.show()
field.setFocus()
note("open")
app.exec()
