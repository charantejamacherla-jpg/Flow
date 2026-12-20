
import sys
import ctypes
from pathlib import Path

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon

from ui.window import SkydiveWindow

APP_ID = "Charan.Skydive.V1"

ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)

BASE_DIR = Path(__file__).resolve().parent
ICON_PATH = BASE_DIR / "skydive_icon.ico"

app = QApplication(sys.argv)
app.setApplicationName("Skydive")
app.setApplicationDisplayName("Skydive")
app.setWindowIcon(QIcon(str(ICON_PATH)))
app.setQuitOnLastWindowClosed(False)

window = SkydiveWindow()
window.show()

sys.exit(app.exec())
