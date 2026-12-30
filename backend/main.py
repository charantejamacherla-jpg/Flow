
import sys
import ctypes
from pathlib import Path

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon

from frontend.window import FlowWindow

APP_ID = "Charan.Flow.V1"

ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ICON_PATH = PROJECT_ROOT / "frontend" / "assets" / "skydive_icon.ico"

app = QApplication(sys.argv)
app.setApplicationName("Flow")
app.setApplicationDisplayName("Flow")
app.setWindowIcon(QIcon(str(ICON_PATH)))
app.setQuitOnLastWindowClosed(False)

window = FlowWindow()
window.hide()

sys.exit(app.exec())
