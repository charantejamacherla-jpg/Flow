
import sys
import html
import threading
from pathlib import Path
from datetime import datetime

from PySide6.QtCore import Qt, Signal, QObject
from PySide6.QtGui import QPixmap, QAction, QIcon
from PySide6.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTextEdit,
    QLineEdit,
    QPushButton,
    QLabel,
    QSystemTrayIcon,
    QMenu,
    QApplication,
)

from core.brain import ask_skydive
from core.tools import execute_tool
from core.screen import save_screenshot


class WorkerSignals(QObject):
    finished = Signal(str)


class SkydiveWindow(QMainWindow):

    def __init__(self):
        super().__init__()

        base_dir = Path(__file__).resolve().parent.parent
        icon_path = base_dir / "skydive_icon.ico"

        self.app_icon = QIcon(str(icon_path))

        self.setWindowTitle("Skydive - Desktop AI Assistant")
        self.setWindowIcon(self.app_icon)
        self.resize(750, 550)

        self.signals = WorkerSignals()
        self.signals.finished.connect(self.display_response)

        self.init_ui()
        self.init_tray()

    def init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)

        layout = QVBoxLayout(central)

        self.status = QLabel("Skydive is ready.")
        layout.addWidget(self.status)

        self.chat_display = QTextEdit()
        self.chat_display.setReadOnly(True)
        layout.addWidget(self.chat_display)

        self.screenshot_preview = QLabel("Desktop preview")
        self.screenshot_preview.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )
        self.screenshot_preview.setMinimumHeight(120)
        layout.addWidget(self.screenshot_preview)

        controls = QHBoxLayout()

        self.message_input = QLineEdit()
        self.message_input.setPlaceholderText(
            "Ask Skydive to do something..."
        )
        self.message_input.returnPressed.connect(self.send_message)

        self.send_button = QPushButton("Send")
        self.send_button.clicked.connect(self.send_message)

        self.capture_button = QPushButton("Capture Screen")
        self.capture_button.clicked.connect(self.capture_desktop)

        controls.addWidget(self.message_input)
        controls.addWidget(self.send_button)
        controls.addWidget(self.capture_button)

        layout.addLayout(controls)

        self.add_chat_message(
            "Skydive",
            "Hello! I'm ready to help you control your desktop."
        )

    def init_tray(self):
        self.tray = QSystemTrayIcon(self.app_icon, self)
        self.tray.setToolTip("Skydive - Desktop AI Assistant")

        menu = QMenu()

        open_action = QAction("Open Skydive", self)
        open_action.triggered.connect(self.show_window)

        hide_action = QAction("Hide Skydive", self)
        hide_action.triggered.connect(self.hide)

        exit_action = QAction("Exit Skydive", self)
        exit_action.triggered.connect(QApplication.quit)

        menu.addAction(open_action)
        menu.addAction(hide_action)
        menu.addSeparator()
        menu.addAction(exit_action)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.tray_clicked)
        self.tray.show()

    def tray_clicked(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.show_window()

    def show_window(self):
        self.show()
        self.raise_()
        self.activateWindow()
        self.message_input.setFocus()

    def closeEvent(self, event):
        event.ignore()
        self.hide()

        self.tray.showMessage(
            "Skydive",
            "Skydive is still running in the system tray.",
            QSystemTrayIcon.MessageIcon.Information,
            2000,
        )

    def add_chat_message(self, sender, message):
        safe_sender = html.escape(str(sender))
        safe_message = html.escape(str(message)).replace(
            "\n", "<br>"
        )

        self.chat_display.append(
            f"<b>{safe_sender}:</b> {safe_message}"
        )

    def process_command(self, command):
        command = command.lower().strip()
        command = command.rstrip(".!?").strip()

        app_commands = {
            "open notepad": "notepad",
            "launch notepad": "notepad",
            "start notepad": "notepad",
            "open calculator": "calculator",
            "launch calculator": "calculator",
            "start calculator": "calculator",
            "open chrome": "chrome",
            "launch chrome": "chrome",
            "start chrome": "chrome",
            "open browser": "chrome",
            "launch browser": "chrome",
        }

        if command in app_commands:
            return execute_tool(
                "open_app",
                {"app_name": app_commands[command]}
            )

        if command.startswith("focus "):
            return execute_tool(
                "focus_window",
                {"title": command[6:].strip()}
            )

        if command.startswith("switch to "):
            return execute_tool(
                "focus_window",
                {"title": command[10:].strip()}
            )

        if command in (
            "capture screen",
            "take screenshot",
            "take a screenshot",
            "capture desktop",
        ):
            return execute_tool("capture_screen", {})

        if command in (
            "list windows",
            "show windows",
            "show open windows",
            "what windows are open",
        ):
            return execute_tool("list_windows", {})

        if command in (
            "desktop info",
            "get desktop info",
            "where is my mouse",
        ):
            return execute_tool("get_desktop_info", {})

        if any(phrase in command for phrase in (
            "what time",
            "tell me the time",
            "current time",
            "time now",
        )):
            return datetime.now().astimezone().strftime(
                "The current time is %I:%M %p."
            )

        return None

    def send_message(self):
        message = self.message_input.text().strip()

        if not message:
            return

        self.message_input.clear()
        self.add_chat_message("You", message)

        command_response = self.process_command(message)

        if command_response is not None:
            self.add_chat_message("Skydive", command_response)
            self.status.setText("Ready")
            return

        self.status.setText("Skydive is thinking...")
        self.send_button.setEnabled(False)

        threading.Thread(
            target=self.brain_thread,
            args=(message,),
            daemon=True,
        ).start()

    def brain_thread(self, message):
        try:
            response = ask_skydive(message)
        except Exception as error:
            response = f"Error: {error}"

        self.signals.finished.emit(str(response))

    def display_response(self, response):
        self.add_chat_message("Skydive", response)
        self.status.setText("Ready")
        self.send_button.setEnabled(True)

    def capture_desktop(self):
        try:
            path = save_screenshot()
            pixmap = QPixmap(path)

            if not pixmap.isNull():
                self.screenshot_preview.setPixmap(
                    pixmap.scaled(
                        600,
                        300,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )

            self.add_chat_message(
                "Skydive",
                f"Desktop screenshot captured locally: {path}"
            )

        except Exception as error:
            self.add_chat_message(
                "Skydive",
                f"Screenshot error: {error}"
            )
