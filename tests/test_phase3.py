import os
import threading
import time
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from backend import brain, cancellation
from frontend.window import FlowWindow
from frontend.taskbar_glow import (
    STATE_IDLE,
    STATE_LISTENING,
    STATE_THINKING,
    STATE_EXECUTING,
    TaskbarGlowOverlay,
)


_APP = QApplication.instance() or QApplication([])


def test_begin_and_cancel_current_command():
    first = cancellation.begin_command()
    assert cancellation.is_cancelled(first) is False

    assert cancellation.cancel_current_command() == first.command_id
    assert cancellation.is_cancelled(first) is True

    cancellation.finish_command(first)


def test_new_command_cannot_be_cancelled_by_previous_command(monkeypatch):
    first = cancellation.begin_command()
    first.cancel()
    second = cancellation.begin_command()

    assert cancellation.is_cancelled(first) is True
    assert cancellation.is_cancelled(second) is False

    cancellation.finish_command(second)
    cancellation.finish_command(first)


def test_cancelled_brain_sequence_stops_before_later_action(monkeypatch):
    command = cancellation.begin_command()
    mock_execute = Mock(
        return_value=brain.ExecutionResult(
            "success",
            "Opened example",
        )
    )
    monkeypatch.setattr(brain, "execute_tool_result", mock_execute)

    command.cancel()
    result = brain.execute_local_actions_result([
        ("open_url", {"url": "https://example.com"}),
        ("capture_screen", {}),
    ])

    assert "cancelled" in result.message.lower()
    assert mock_execute.call_count == 0

    cancellation.finish_command(command)


@pytest.fixture
def flow_window(monkeypatch):
    monkeypatch.setattr(
        "frontend.window.QTimer.singleShot",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        QSystemTrayIcon,
        "show",
        lambda *_args: None,
    )
    window = FlowWindow()
    window.show()
    _APP.processEvents()

    yield window

    if hasattr(window, "taskbar_glow"):
        window.taskbar_glow.stop()
    window.response_bubble.hide()
    window.tray.hide()
    window.hide()
    window.deleteLater()
    _APP.processEvents()


def test_stop_button_is_available_during_processing(
    flow_window,
    monkeypatch,
):
    monkeypatch.setattr(
        flow_window,
        "process_command",
        lambda _command: None,
    )
    flow_window.process_message("open notepad")

    assert flow_window.is_processing is True
    assert flow_window.response_bubble.stop_button.isVisible()

    flow_window.stop_current_command()

    assert flow_window.is_processing is False
    assert flow_window.response_bubble.stop_button.isHidden()
    assert flow_window._cancelled_command_id is not None


def test_stop_ignores_old_worker_result(flow_window, monkeypatch):
    monkeypatch.setattr(flow_window, "brain_thread", lambda *_args: None)
    flow_window.process_message("perform work")
    cancellation_context = flow_window._current_command_cancellation
    command_id = cancellation_context.command_id
    flow_window.stop_current_command()

    ui_thread_id = threading.get_ident()
    bubble_thread_ids = []
    original = flow_window.response_bubble.show_response

    def track(response):
        bubble_thread_ids.append(threading.get_ident())
        original(response)

    monkeypatch.setattr(flow_window.response_bubble, "show_response", track)
    flow_window.display_command_response(
        "Old command completed",
        command_id,
    )

    assert bubble_thread_ids == []
    assert flow_window.is_processing is False
    assert cancellation_context.cancelled is True


def test_taskbar_glow_states_hide_or_animate():
    overlay = TaskbarGlowOverlay()

    overlay.set_state(STATE_IDLE)
    assert overlay.state == STATE_IDLE
    assert overlay.isHidden()

    overlay.set_state(STATE_LISTENING)
    overlay.set_taskbar_rect({
        "left": 0,
        "top": 900,
        "right": 1920,
        "bottom": 1080,
    })
    overlay.set_visible_for_taskbar(True)

    assert overlay.state == STATE_LISTENING
    assert overlay.width() == 1920
    assert overlay.height() == 4

    overlay.set_state(STATE_THINKING)
    assert overlay.state == STATE_THINKING

    overlay.set_state(STATE_EXECUTING)
    assert overlay.state == STATE_EXECUTING

    overlay.close()
    overlay.deleteLater()
