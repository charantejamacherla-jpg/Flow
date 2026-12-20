
import sys
import ctypes
from pathlib import Path

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon

from ui.window import FlowWindow

APP_ID = "Charan.Flow.V1"

ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)

BASE_DIR = Path(__file__).resolve().parent
ICON_PATH = BASE_DIR / "skydive_icon.ico"

app = QApplication(sys.argv)
app.setApplicationName("Flow")
app.setApplicationDisplayName("Flow")
app.setWindowIcon(QIcon(str(ICON_PATH)))
app.setQuitOnLastWindowClosed(False)

window = FlowWindow()
window.show()

sys.exit(app.exec())
