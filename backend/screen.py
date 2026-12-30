import mss
from PIL import Image


def capture_screen():
    with mss.mss() as sct:
        monitor = sct.monitors[1]
        screenshot = sct.grab(monitor)

        return Image.frombytes(
            "RGB",
            screenshot.size,
            screenshot.rgb
        )


def save_screenshot(path="screenshot.png"):
    image = capture_screen()
    image.save(path)
    return path