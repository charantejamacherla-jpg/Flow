
import threading
from pathlib import Path
from datetime import datetime

from PySide6.QtCore import Qt, Signal, QObject, QTimer, QPoint, QRect, Slot
from PySide6.QtGui import QAction, QIcon, QGuiApplication, QPalette
from PySide6.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QPushButton,
    QFrame,
    QLabel,
    QScrollArea,
    QSystemTrayIcon,
    QMenu,
    QApplication,
)

from backend.brain import ask_skydive
from backend.tools import execute_tool
from backend.voice import listen
from backend.cancellation import (
    begin_command,
    cancel_current_command,
    finish_command,
)
from frontend.taskbar_glow import TaskbarGlowManager


class WorkerSignals(QObject):
    finished = Signal(str)
    finished_with_id = Signal(str, str)
    voice_finished = Signal(str)


class FlowButton(QPushButton):

    voice_requested = Signal()

    def __init__(self, parent):
        super().__init__(parent)

        self.flow_window = parent
        self.drag_start = None
        self.window_start = None
        self.dragged = False

        self.setFixedSize(56, 56)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("Flow - Listening automatically. Drag to move.")

        self.setStyleSheet("""
            QPushButton {
                background-color: #171923;
                border: 2px solid #6C8CFF;
                border-radius: 28px;
                padding: 10px;
            }

            QPushButton:hover {
                background-color: #252B40;
                border-color: #91A8FF;
            }

            QPushButton:disabled {
                background-color: #30364A;
                border-color: #888888;
            }
        """)

    def mousePressEvent(self, event):

        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_start = event.globalPosition().toPoint()
            self.window_start = self.flow_window.pos()
            self.dragged = False

            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        if event.button() == Qt.MouseButton.RightButton:
            self.flow_window.show_bubble_menu(
                event.globalPosition().toPoint()
            )
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):

        if (
            self.drag_start is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            current = event.globalPosition().toPoint()
            difference = current - self.drag_start

            if difference.manhattanLength() > QApplication.startDragDistance():
                self.dragged = True

            if self.dragged:
                self.flow_window.move(
                    self.window_start + difference
                )

            event.accept()
            return

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):

        if event.button() == Qt.MouseButton.LeftButton:

            self.setCursor(Qt.CursorShape.OpenHandCursor)

            if not self.dragged:
                self.voice_requested.emit()

            self.drag_start = None
            self.window_start = None
            self.dragged = False

            event.accept()
            return

        super().mouseReleaseEvent(event)


class ResponseBubble(QWidget):
    stop_requested = Signal()

    CONTENT_WIDTH = 316
    MAX_CONTENT_HEIGHT = 260
    MIN_DISPLAY_MS = 5000
    MAX_DISPLAY_MS = 20000

    def __init__(self, parent):
        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        super().__init__(parent, flags)

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedWidth(self.CONTENT_WIDTH + 44)

        palette = QApplication.palette()
        light_mode = (
            palette.color(QPalette.ColorRole.Window).lightness() >= 128
        )
        surface = "#F5F6FA" if light_mode else "#171923"
        foreground = "#171923" if light_mode else "#F3F4F6"

        self.frame = QFrame(self)
        self.frame.setObjectName("responseBubbleFrame")
        self.frame.setStyleSheet(
            "QFrame#responseBubbleFrame {"
            f"background-color: {surface};"
            "border: 1px solid #6C8CFF;"
            "border-radius: 12px;"
            "}"
        )

        self.content_label = QLabel()
        self.content_label.setWordWrap(True)
        self.content_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        self.content_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.content_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.content_label.setStyleSheet(
            f"color: {foreground}; background: transparent; border: none;"
        )

        self.scroll_area = QScrollArea(self.frame)
        self.scroll_area.setWidget(self.content_label)
        self.scroll_area.setWidgetResizable(False)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.scroll_area.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.scroll_area.setFixedWidth(self.CONTENT_WIDTH + 20)
        self.scroll_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll_area.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
        )

        frame_layout = QVBoxLayout(self.frame)
        frame_layout.setContentsMargins(12, 10, 12, 10)
        frame_layout.addWidget(self.scroll_area)

        self.stop_button = QPushButton("Stop", self.frame)
        self.stop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_button.setFixedHeight(26)
        self.stop_button.setStyleSheet("""
            QPushButton {
                background-color: #4A1E29;
                color: #FFFFFF;
                border: 1px solid #FF6B7A;
                border-radius: 8px;
                padding: 2px 10px;
            }
            QPushButton:hover {
                background-color: #652434;
            }
        """)
        self.stop_button.hide()
        self.stop_button.clicked.connect(
            self.stop_requested.emit
        )
        frame_layout.addWidget(self.stop_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.frame)

        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self.hide)

    def show_processing(self, message="Processing command..."):
        self.hide_timer.stop()
        self.stop_button.show()
        self.show_response(message)
        self.hide_timer.stop()

    def hide_stop(self):
        self.stop_button.hide()

    def show_response(self, response):
        response = str(response)
        self.content_label.setText(response)

        text_bounds = self.content_label.fontMetrics().boundingRect(
            QRect(0, 0, self.CONTENT_WIDTH, 100000),
            Qt.TextFlag.TextWordWrap,
            response,
        )
        content_height = max(24, text_bounds.height() + 8)
        self.content_label.setFixedSize(
            self.CONTENT_WIDTH,
            content_height,
        )
        self.scroll_area.setFixedHeight(
            min(content_height, self.MAX_CONTENT_HEIGHT)
        )
        self.adjustSize()
        self.position_near_icon()
        self.show()
        self.raise_()

        duration = min(
            self.MAX_DISPLAY_MS,
            max(
                self.MIN_DISPLAY_MS,
                self.MIN_DISPLAY_MS + len(response) * 12,
            ),
        )
        self.hide_timer.start(duration)

    def position_near_icon(self):
        anchor = self.parentWidget()
        if anchor is None:
            return

        origin = anchor.mapToGlobal(QPoint(0, 0))
        screen = anchor.screen() or QGuiApplication.primaryScreen()

        if screen is None:
            self.move(origin.x() - self.width() - 12, origin.y())
            return

        bounds = screen.availableGeometry()
        x = origin.x() - self.width() - 12

        if x < bounds.left():
            x = origin.x() + anchor.width() + 12

        x = min(x, bounds.right() - self.width() + 1)
        x = max(bounds.left(), x)

        y = origin.y()
        if y + self.height() > bounds.bottom() + 1:
            y = bounds.bottom() - self.height() + 1

        y = max(bounds.top(), y)
        self.move(x, y)


class FlowWindow(QMainWindow):

    def __init__(self):
        super().__init__()

        base_dir = Path(__file__).resolve().parent.parent
        icon_path = base_dir / "frontend" / "assets" / "skydive_icon.ico"

        self.app_icon = QIcon(str(icon_path))

        self.setWindowTitle("Flow")
        self.setWindowIcon(self.app_icon)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )

        self.setAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground
        )

        self.setFixedSize(64, 64)

        self.is_processing = False
        self.is_listening = False
        self._current_command_cancellation = None
        self._cancelled_command_id = None
        self.response_bubble = ResponseBubble(self)
        self.response_bubble.stop_requested.connect(
            self.stop_current_command
        )

        self.signals = WorkerSignals()

        self.signals.finished.connect(
            self.display_response
        )
        self.signals.finished_with_id.connect(
            self.display_command_response
        )

        self.signals.voice_finished.connect(
            self.handle_voice_result
        )

        self.init_ui()
        self.init_tray()
        self.taskbar_glow = TaskbarGlowManager(self)
        self.position_initially()
        self.set_flow_state("idle")
        QApplication.instance().aboutToQuit.connect(
            self.shutdown_glow
        )
        QTimer.singleShot(250, self.start_voice)

    def init_ui(self):

        central = QWidget()
        self.setCentralWidget(central)

        layout = QVBoxLayout(central)
        layout.setContentsMargins(4, 4, 4, 4)

        self.voice_button = FlowButton(self)
        self.voice_button.setIcon(self.app_icon)
        self.voice_button.setIconSize(
            self.voice_button.size() * 0.55
        )

        self.voice_button.voice_requested.connect(
            self.start_voice
        )

        layout.addWidget(self.voice_button)

    def position_initially(self):

        screen = QGuiApplication.primaryScreen()

        if screen:
            geometry = screen.availableGeometry()

            x = geometry.right() - self.width() - 25
            y = geometry.top() + 25

            self.move(x, y)

    def moveEvent(self, event):
        super().moveEvent(event)

        if (
            hasattr(self, "response_bubble")
            and self.response_bubble.isVisible()
        ):
            self.response_bubble.position_near_icon()

    def init_tray(self):

        self.tray = QSystemTrayIcon(self.app_icon, self)
        self.tray.setToolTip("Flow - Voice Assistant")

        menu = QMenu()

        open_action = QAction("Show Flow", self)
        open_action.triggered.connect(self.show_window)

        listen_action = QAction("Start Listening", self)
        listen_action.triggered.connect(self.start_voice)

        stop_action = QAction("Stop Current Command", self)
        stop_action.triggered.connect(self.stop_current_command)

        hide_action = QAction("Hide Flow", self)
        hide_action.triggered.connect(self.hide)

        exit_action = QAction("Exit Flow", self)
        exit_action.triggered.connect(QApplication.quit)

        menu.addAction(open_action)
        menu.addAction(listen_action)
        menu.addAction(stop_action)
        menu.addAction(hide_action)
        menu.addSeparator()
        menu.addAction(exit_action)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.tray_clicked)
        self.tray.show()

    def show_bubble_menu(self, position):

        menu = QMenu(self)

        listen_action = menu.addAction("Start Listening")
        hide_action = menu.addAction("Hide Flow")

        menu.addSeparator()

        exit_action = menu.addAction("Exit Flow")

        selected = menu.exec(position)

        if selected == listen_action:
            self.start_voice()

        elif selected == hide_action:
            self.hide()

        elif selected == exit_action:
            QApplication.quit()

    def tray_clicked(self, reason):

        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.show_window()

    def shutdown_glow(self):
        if hasattr(self, "taskbar_glow"):
            self.taskbar_glow.stop()

    def show_window(self):
        # The permanent floating logo is replaced by the taskbar glow.
        # Keep the traditional action available without recreating the old
        # desktop widget.
        self.hide()
        self.response_bubble.show_response(
            "Flow is running."
        )

    def closeEvent(self, event):

        event.ignore()
        self.hide()
        cancel_current_command()

        if hasattr(self, "taskbar_glow"):
            self.taskbar_glow.stop()

        self.tray.showMessage(
            "Flow",
            "Flow is still running in the system tray.",
            QSystemTrayIcon.MessageIcon.Information,
            2000,
        )

    def set_status(self, message):

        self.voice_button.setToolTip(
            f"Flow - {message}"
        )

        self.tray.setToolTip(
            f"Flow - {message}"
        )

        if "Listening" in message:
            self.set_flow_state("listening")
        elif "Thinking" in message or "Heard:" in message:
            self.set_flow_state("thinking")
        elif "Executing" in message:
            self.set_flow_state("executing")
        elif "Stopped" in message or "Ready" in message:
            self.set_flow_state("idle")

    def set_flow_state(self, state):
        if hasattr(self, "taskbar_glow"):
            self.taskbar_glow.set_state(state)

    def start_voice(self):

        if self.is_processing or self.is_listening:
            return

        self.is_listening = True
        self.voice_button.setEnabled(False)

        self.set_status("Listening... Speak now.")

        threading.Thread(
            target=self.voice_thread,
            daemon=True,
        ).start()

    def voice_thread(self):

        try:
            recognized = listen()

        except Exception as error:
            recognized = f"error:{error}"

        self.signals.voice_finished.emit(
            str(recognized)
        )

    def handle_voice_result(self, recognized):

        self.is_listening = False
        self.voice_button.setEnabled(True)

        if recognized.lower().startswith("error:"):

            self.set_status("Voice recognition error")

            self.tray.showMessage(
                "Flow - Voice Error",
                recognized,
                QSystemTrayIcon.MessageIcon.Warning,
                4000,
            )

            QTimer.singleShot(1000, self.start_voice)
            return

        if not recognized.strip():

            self.set_status("Waiting for voice...")
            QTimer.singleShot(300, self.start_voice)
            return

        self.set_status(f"Heard: {recognized}")

        self.process_message(recognized.strip())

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

    def process_message(self, message):

        self.is_processing = True
        self.voice_button.setEnabled(False)
        cancellation = begin_command()
        self._current_command_cancellation = cancellation
        self._cancelled_command_id = None
        self.response_bubble.show_processing(
            f"Processing: {message}"
        )
        self.set_status("Thinking...")
        self.set_flow_state("executing")

        command_response = self.process_command(message)

        if command_response is not None:

            self.set_status("Ready")
            self.response_bubble.hide_stop()
            self.response_bubble.show_response(str(command_response))

            self.tray.showMessage(
                "Flow",
                str(command_response)[:500],
                QSystemTrayIcon.MessageIcon.Information,
                3000,
            )

            self.is_processing = False
            finish_command(cancellation)
            self._current_command_cancellation = None

            QTimer.singleShot(250, self.start_voice)
            return

        threading.Thread(
            target=self.brain_thread,
            args=(message, cancellation),
            daemon=True,
        ).start()

    def brain_thread(self, message, cancellation=None):

        try:
            response = ask_skydive(message, cancellation=cancellation)

        except Exception as error:
            response = f"Error: {error}"

        command_id = (
            cancellation.command_id
            if cancellation is not None
            else ""
        )
        self.signals.finished_with_id.emit(
            str(response),
            command_id,
        )

    @Slot(str, str)
    def display_command_response(self, response, command_id):
        cancellation = self._current_command_cancellation

        if (
            cancellation is not None
            and command_id
            and command_id != cancellation.command_id
        ):
            return

        if (
            self._cancelled_command_id
            and command_id == self._cancelled_command_id
        ):
            return

        if cancellation is not None:
            finish_command(cancellation)
            self._current_command_cancellation = None

        self.display_response(response)

    def stop_current_command(self):
        cancellation = self._current_command_cancellation

        if cancellation is None:
            if cancel_current_command() is not None:
                return
            return

        command_id = cancellation.command_id
        cancel_current_command()
        self._cancelled_command_id = command_id
        finish_command(cancellation)
        self._current_command_cancellation = None
        self.is_processing = False
        self.voice_button.setEnabled(True)
        self.set_status("Stopped")
        self.response_bubble.hide_stop()
        self.response_bubble.show_response(
            "Command stopped."
        )

        self.tray.showMessage(
            "Flow",
            "Command stopped.",
            QSystemTrayIcon.MessageIcon.Information,
            3000,
        )

        QTimer.singleShot(300, self.start_voice)

    @Slot(str)
    def display_response(self, response):

        self.set_status("Ready")
        self.set_flow_state("responding")
        QTimer.singleShot(800, lambda: self.set_flow_state("idle"))
        response = str(response)
        self.response_bubble.hide_stop()
        self.response_bubble.show_response(response)

        self.tray.showMessage(
            "Flow",
            response[:500],
            QSystemTrayIcon.MessageIcon.Information,
            5000,
        )

        self.is_processing = False
        self.voice_button.setEnabled(True)

        QTimer.singleShot(1000, self.start_voice)


SkydiveWindow = FlowWindow
