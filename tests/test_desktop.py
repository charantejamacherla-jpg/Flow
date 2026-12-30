
import pytest
from unittest.mock import patch

from backend import desktop


def test_move_mouse_rejects_out_of_screen_coordinates():
    result = desktop.move_mouse(-1, 100)
    assert result == "Error: Coordinates are outside the screen."


def test_move_mouse_accepts_valid_coordinates():
    with patch("backend.desktop.pyautogui.moveTo") as mock_move:
        result = desktop.move_mouse(100, 100)

    assert result == "Mouse moved to (100, 100)."
    mock_move.assert_called_once_with(100, 100, duration=0.55)


def test_click_mouse_requires_both_coordinates():
    result = desktop.click_mouse(100, None)
    assert result == "Error: Provide both coordinates or neither."


def test_press_key_rejects_unsafe_key():
    result = desktop.press_key("unknown_key")
    assert result == "Error: Key is not allowed."


def test_press_key_accepts_allowed_key():
    with patch("backend.desktop.pyautogui.press") as mock_press:
        result = desktop.press_key("enter")

    assert result == "Pressed enter."
    mock_press.assert_called_once_with("enter")


def test_hotkey_rejects_empty_input():
    assert desktop.hotkey() == "Error: No keys provided."


def test_hotkey_rejects_more_than_four_keys():
    result = desktop.hotkey("ctrl", "alt", "shift", "a", "b")
    assert result == "Error: Maximum four keys per shortcut."


def test_type_text_rejects_non_string():
    assert desktop.type_text(123) == "Error: Text must be a string."


def test_type_text_rejects_over_1000_characters():
    result = desktop.type_text("a" * 1001)
    assert result == "Error: Text exceeds the 1000-character limit."


def test_scroll_rejects_invalid_direction():
    assert desktop.scroll_page("left") == "Error: Direction must be up or down."


def test_scroll_rejects_invalid_amount():
    result = desktop.scroll_page("up", 25)
    assert result == "Error: Scroll amount must be between 1 and 20."
