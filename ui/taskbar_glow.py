import ctypes
import math
from ctypes import wintypes

from PySide6.QtCore import QObject, QTimer, QRect, Qt
from PySide6.QtGui import QPainter, QColor
from PySide6.QtWidgets import QWidget


STATE_IDLE = "idle"
STATE_LISTENING = "listening"
STATE_THINKING = "thinking"
STATE_EXECUTING = "executing"
STATE_RESPONDING = "responding"
STATE_STOPPED = "stopped"


def _get_taskbar_windows():
    user32 = ctypes.windll.user32
    rects = []
    seen = set()

    def add_window(handle):
        if not handle or handle in seen:
            return

        class_name = ctypes.create_string_buffer(256)
        if not user32.GetClassNameA(
            handle,
            class_name,
            len(class_name),
        ):
            return

        name = class_name.value.decode("ascii", "ignore")
        if name not in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            return

        seen.add(handle)
        rect = wintypes.RECT()

        if not user32.GetWindowRect(handle, ctypes.byref(rect)):
            return

        if rect.right <= rect.left or rect.bottom <= rect.top:
            return

        rects.append(
            {
                "handle": handle,
                "left": rect.left,
                "top": rect.top,
                "right": rect.right,
                "bottom": rect.bottom,
            }
        )

    try:
        primary = user32.FindWindowW("Shell_TrayWnd", None)
        add_window(primary)
    except Exception:
        pass

    try:
        enum_proc = ctypes.WINFUNCTYPE(
            ctypes.c_bool,
            wintypes.HWND,
            wintypes.LPARAM,
        )(lambda handle, _lparam: (add_window(handle) or True))

        user32.EnumWindows(enum_proc, 0)
    except Exception:
        pass

    return rects


def _taskbar_is_visible(taskbar):
    user32 = ctypes.windll.user32
    handle = taskbar["handle"]

    if not user32.IsWindowVisible(handle):
        return False

    width = taskbar["right"] - taskbar["left"]
    height = taskbar["bottom"] - taskbar["top"]

    try:
        shell32 = ctypes.windll.shell32

        appbar_state = shell32.SHAppBarMessage
        appbar_state.restype = wintypes.UINT
    except Exception:
        appbar_state = None

    if appbar_state is not None:
        try:
            appbar_state.argtypes = [
                wintypes.DWORD,
                ctypes.POINTER(ctypes.c_void_p),
            ]
        except Exception:
            pass

    # Auto-hide taskbars reveal with a full-height rectangle. Hidden
    # taskbars retain only a very thin screen-edge rectangle.
    if height <= 3 or width <= 3:
        return False

    return True


class TaskbarGlowOverlay(QWidget):
    def __init__(self):
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        super().__init__(None, flags)

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.state = STATE_IDLE
        self.phase = 0.0
        self.respond_until = 0
        self.animation_timer = QTimer(self)
        self.animation_timer.setInterval(32)
        self.animation_timer.timeout.connect(self._animate)
        self.animation_timer.start()

    def set_taskbar_rect(self, rect):
        left = rect["left"]
        top = rect["top"]
        right = rect["right"]
        bottom = rect["bottom"]
        width = max(1, right - left)
        height = max(1, bottom - top)

        if width >= height:
            self.setGeometry(left, top, width, 4)
        else:
            self.setGeometry(left, top, 4, height)

    def set_state(self, state):
        self.state = state
        self.phase = 0.0

        if state in (STATE_IDLE, STATE_STOPPED):
            self.hide()
            return

        if self.isVisible():
            self.update()

    def set_visible_for_taskbar(self, visible):
        if visible and self.state not in (STATE_IDLE, STATE_STOPPED):
            self.show()
            self.raise_()
        else:
            self.hide()

    def _animate(self):
        if not self.isVisible():
            return

        self.phase = (self.phase + 0.06) % (math.tau * 100)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(QRect(0, 0, self.width(), self.height()), QColor(0, 0, 0, 0))

        width = self.width()
        height = self.height()
        horizontal = width >= height

        if self.state == STATE_LISTENING:
            intensity = 0.55 + (math.sin(self.phase) + 1.0) * 0.18
        elif self.state == STATE_THINKING:
            intensity = 0.55 + (math.sin(self.phase * 1.8) + 1.0) * 0.14
        elif self.state == STATE_RESPONDING:
            intensity = 0.85 + (math.sin(self.phase * 3.0) + 1.0) * 0.07
        elif self.state == STATE_EXECUTING:
            intensity = 0.8
        else:
            intensity = 0.0

        alpha = max(0, min(255, int(220 * intensity)))
        glow_alpha = max(0, min(80, int(50 * intensity)))

        cyan = QColor(70, 205, 255, alpha)
        glow = QColor(40, 170, 255, glow_alpha)

        if horizontal:
            painter.fillRect(
                0,
                0,
                width,
                max(1, height),
                glow,
            )

            painter.fillRect(
                0,
                0,
                width,
                2,
                cyan,
            )

            if self.state == STATE_EXECUTING:
                sweep_width = max(24, min(120, width // 6))
                position = int((self.phase * 35) % (width + sweep_width)) - sweep_width
                painter.fillRect(
                    position,
                    0,
                    sweep_width,
                    2,
                    QColor(180, 240, 255, 255),
                )
        else:
            painter.fillRect(0, 0, max(1, width), height, glow)
            painter.fillRect(0, 0, 2, height, cyan)

            if self.state == STATE_EXECUTING:
                sweep_height = max(24, min(120, height // 6))
                position = int((self.phase * 35) % (height + sweep_height)) - sweep_height
                painter.fillRect(
                    0,
                    position,
                    2,
                    sweep_height,
                    QColor(180, 240, 255, 255),
                )


class TaskbarGlowManager(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = STATE_IDLE
        self.overlays = []
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(100)
        self.poll_timer.timeout.connect(self.refresh)
        self.poll_timer.start()
        self.refresh()

    def set_state(self, state):
        self.state = state

        for overlay in self.overlays:
            overlay.set_state(state)

    def refresh(self):
        taskbars = _get_taskbar_windows()

        while len(self.overlays) < len(taskbars):
            self.overlays.append(TaskbarGlowOverlay())

        while len(self.overlays) > len(taskbars):
            overlay = self.overlays.pop()
            overlay.close()
            overlay.deleteLater()

        for index, taskbar in enumerate(taskbars):
            overlay = self.overlays[index]
            overlay.set_taskbar_rect(taskbar)
            overlay.set_visible_for_taskbar(
                _taskbar_is_visible(taskbar)
            )
            overlay.set_state(self.state)

    def stop(self):
        self.poll_timer.stop()

        for overlay in self.overlays:
            overlay.close()
            overlay.deleteLater()

        self.overlays = []
