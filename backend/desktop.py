
import time
import pyautogui
import win32gui
import win32con

# Safety settings
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.02

SCREEN_WIDTH, SCREEN_HEIGHT = pyautogui.size()

# Explicitly approved keyboard keys
ALLOWED_KEYS = {
    "enter", "esc", "tab", "space",
    "backspace", "delete",
    "up", "down", "left", "right",
    "home", "end", "pageup", "pagedown",
    "ctrl", "alt", "shift", "win",
    "f1", "f2", "f3", "f4", "f5",
    "f6", "f7", "f8", "f9", "f10",
    "f11", "f12",
    "a", "b", "c", "d", "e", "f",
    "g", "h", "i", "j", "k", "l",
    "m", "n", "o", "p", "q", "r",
    "s", "t", "u", "v", "w", "x",
    "y", "z",
    "0", "1", "2", "3", "4",
    "5", "6", "7", "8", "9",
}


def get_desktop_info():
    x, y = pyautogui.position()

    return {
        "screen_width": SCREEN_WIDTH,
        "screen_height": SCREEN_HEIGHT,
        "mouse_x": x,
        "mouse_y": y,
    }


def move_mouse(x, y):
    x = int(x)
    y = int(y)

    if not (0 <= x < SCREEN_WIDTH and 0 <= y < SCREEN_HEIGHT):
        return "Error: Coordinates are outside the screen."

    pyautogui.moveTo(x, y, duration=0.55)
    return f"Mouse moved to ({x}, {y})."


def click_mouse(x=None, y=None):
    if x is not None and y is not None:
        x = int(x)
        y = int(y)

        if not (0 <= x < SCREEN_WIDTH and 0 <= y < SCREEN_HEIGHT):
            return "Error: Coordinates are outside the screen."

        pyautogui.click(x, y)

    elif x is None and y is None:
        pyautogui.click()

    else:
        return "Error: Provide both coordinates or neither."

    return "Mouse click completed."


def press_key(key):
    key = str(key).lower().strip()

    if key not in ALLOWED_KEYS:
        return "Error: Key is not allowed."

    pyautogui.press(key)
    return f"Pressed {key}."


def hotkey(*keys):
    if not keys:
        return "Error: No keys provided."

    keys = [str(key).lower().strip() for key in keys]

    if any(key not in ALLOWED_KEYS for key in keys):
        return "Error: One or more keys are not allowed."

    if len(keys) > 4:
        return "Error: Maximum four keys per shortcut."

    pyautogui.hotkey(*keys)
    return f"Keyboard shortcut executed: {' + '.join(keys)}."


def type_text(text):
    if not isinstance(text, str):
        return "Error: Text must be a string."

    if len(text) > 1000:
        return "Error: Text exceeds the 1000-character limit."

    pyautogui.write(text, interval=0.001)
    return "Text entered."


def scroll_page(direction, amount=3):
    direction = str(direction).lower().strip()

    if direction not in ("up", "down"):
        return "Error: Direction must be up or down."

    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return "Error: Scroll amount must be an integer."

    if not 1 <= amount <= 20:
        return "Error: Scroll amount must be between 1 and 20."

    distance = amount if direction == "up" else -amount

    pyautogui.scroll(distance)
    return f"Scrolled {direction}."


def list_windows():
    windows = []

    def callback(hwnd, _):
        title = win32gfrontend.GetWindowText(hwnd)

        if win32gfrontend.IsWindowVisible(hwnd) and title:
            windows.append({
                "hwnd": hwnd,
                "title": title,
            })

    win32gfrontend.EnumWindows(callback, None)
    return windows


def focus_window(title):
    title = str(title).lower().strip()

    matches = [
        window for window in list_windows()
        if window["title"].lower() == title
        or window["title"].lower().endswith(" - " + title)
    ]

    if not matches:
        return f"Window '{title}' not found."

    hwnd = matches[0]["hwnd"]

    try:
        win32gfrontend.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gfrontend.SetForegroundWindow(hwnd)
        time.sleep(0.1)

        return f"Activated: {matches[0]['title']}"

    except Exception as error:
        return f"Could not activate window: {error}"
