"""Qt 6 test window."""
import sys

from PyQt6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

app = QApplication(sys.argv)
win = QWidget()
win.setWindowTitle("Lab Qt 6")
win.resize(420, 300)
label, button, entry = QLabel("Pressed 0 times"), QPushButton("Press me"), QLineEdit()
entry.setPlaceholderText("Type here")
entry.setAccessibleName("Entry")
presses = 0


def pressed():
    global presses
    presses += 1
    label.setText(f"Pressed {presses} times")
    print("button", presses)


button.clicked.connect(pressed)
entry.textChanged.connect(lambda text: print("text", repr(text)))
box = QVBoxLayout(win)
for w in (QLabel("Tiếng Việt: Đường phố Hà Nội. 中文 日本語 한국어"), label, button, entry, QCheckBox("A check box")):
    box.addWidget(w)
win.show()
sys.exit(app.exec())
