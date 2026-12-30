import os
import threading
import time
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from frontend.window import FlowWindow


_APP = QApplication.instance() or QApplication([])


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

    window.response_bubble.hide()
    window.tray.hide()
    window.hide()
    window.deleteLater()
    _APP.processEvents()


def test_display_response_shows_reusable_bubble_and_keeps_tray_notice(
    flow_window,
    monkeypatch,
):
    notification = Mock()
    monkeypatch.setattr(
        QSystemTrayIcon,
        "showMessage",
        notification,
    )
    bubble = flow_window.response_bubble

    flow_window.display_response("First response")
    assert bubble.isVisible()
    assert bubble.content_label.text() == "First response"

    first_duration = bubble.hide_timer.interval()
    second_response = "A longer response. " * 120
    flow_window.display_response(second_response)

    assert flow_window.response_bubble is bubble
    assert bubble.content_label.text() == second_response
    assert bubble.hide_timer.isActive()
    assert bubble.hide_timer.interval() > first_duration
    assert bubble.scroll_area.height() <= bubble.MAX_CONTENT_HEIGHT
    assert notification.call_count == 2
    notification.assert_called_with(
        "Flow",
        second_response[:500],
        QSystemTrayIcon.MessageIcon.Information,
        5000,
    )


def test_direct_command_response_also_uses_bubble_and_keeps_tray_notice(
    flow_window,
    monkeypatch,
):
    notification = Mock()
    monkeypatch.setattr(
        QSystemTrayIcon,
        "showMessage",
        notification,
    )
    monkeypatch.setattr(
        flow_window,
        "process_command",
        lambda _command: "Opened Notepad",
    )

    flow_window.process_message("open notepad")

    assert flow_window.response_bubble.isVisible()
    assert flow_window.response_bubble.content_label.text() == "Opened Notepad"
    notification.assert_called_once_with(
        "Flow",
        "Opened Notepad",
        QSystemTrayIcon.MessageIcon.Information,
        3000,
    )


def test_response_bubble_follows_flow_icon_when_moved(flow_window):
    flow_window.display_response("Response near the icon")
    _APP.processEvents()
    bubble = flow_window.response_bubble
    original_position = bubble.pos()

    flow_window.move(flow_window.x() + 100, flow_window.y() + 80)
    _APP.processEvents()

    assert bubble.isVisible()
    assert bubble.pos() != original_position


def test_response_bubble_hides_when_its_timer_expires(flow_window):
    flow_window.display_response("Temporary response")
    bubble = flow_window.response_bubble

    assert bubble.isVisible()
    assert bubble.hide_timer.interval() >= bubble.MIN_DISPLAY_MS

    bubble.hide_timer.timeout.emit()

    assert not bubble.isVisible()


def test_worker_response_updates_bubble_on_ui_thread(
    flow_window,
    monkeypatch,
):
    ui_thread_id = threading.get_ident()
    update_thread_ids = []
    bubble = flow_window.response_bubble
    show_response = bubble.show_response

    def track_update(response):
        update_thread_ids.append(threading.get_ident())
        show_response(response)

    monkeypatch.setattr(bubble, "show_response", track_update)
    worker = threading.Thread(
        target=lambda: flow_window.signals.finished.emit("Worker response"),
        daemon=True,
    )
    worker.start()
    worker.join()

    deadline = time.monotonic() + 2
    while not update_thread_ids and time.monotonic() < deadline:
        _APP.processEvents()
        time.sleep(0.01)

    assert bubble.content_label.text() == "Worker response"
    assert update_thread_ids == [ui_thread_id]
