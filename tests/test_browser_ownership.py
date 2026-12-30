from unittest.mock import Mock

import pytest

from backend import research


@pytest.fixture(autouse=True)
def clear_browser_state():
    with research._target_state_lock:
        research._last_target_id = None

    yield

    with research._target_state_lock:
        research._last_target_id = None


def _mock_browser_endpoint(monkeypatch, arguments):
    response = Mock(status_code=200)
    response.json.return_value = {
        "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/mock",
    }
    monkeypatch.setattr(research.requests, "get", Mock(return_value=response))

    connection = Mock()
    connection.command.return_value = {"arguments": arguments}
    monkeypatch.setattr(research, "CDPConnection", Mock(return_value=connection))
    return connection


def test_flow_profile_endpoint_is_accepted(monkeypatch):
    connection = _mock_browser_endpoint(
        monkeypatch,
        ["chrome.exe", f"--user-data-dir={research.RESEARCH_PROFILE}"],
    )

    assert research._existing_research_chrome() is True
    connection.close.assert_called_once()


def test_foreign_profile_endpoint_is_rejected(monkeypatch):
    _mock_browser_endpoint(
        monkeypatch,
        ["chrome.exe", r"--user-data-dir=C:\Users\someone\Chrome"],
    )

    with pytest.raises(RuntimeError, match="does not belong"):
        research._existing_research_chrome()


def test_unverifiable_cdp_endpoint_is_rejected(monkeypatch):
    response = Mock(status_code=200)
    response.json.return_value = {"webSocketDebuggerUrl": "ws://browser"}
    monkeypatch.setattr(research.requests, "get", Mock(return_value=response))
    connection = Mock()
    connection.command.side_effect = RuntimeError("method unavailable")
    monkeypatch.setattr(research, "CDPConnection", Mock(return_value=connection))

    with pytest.raises(RuntimeError, match="refusing to attach"):
        research._existing_research_chrome()

    connection.close.assert_called_once()


def test_input_inspection_never_serializes_values_or_sensitive_fields():
    script = research._PAGE_INSPECTION_SCRIPT

    assert "el.value" not in script
    assert "type === \"password\"" in script
    assert "credit.?card" in script
    assert "one[-_ ]?time" in script
    assert "credentialForm" in script


def test_create_tab_records_returned_target_id(monkeypatch):
    target = {
        "id": "opened-target",
        "type": "page",
        "url": "https://example.com",
        "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/opened-target",
    }

    class UrlResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            import json

            return json.dumps(target).encode()

    monkeypatch.setattr(research, "ensure_research_chrome", Mock(return_value=True))
    monkeypatch.setattr(research.urllib.request, "urlopen", lambda *_args, **_kwargs: UrlResponse())
    command_token = research.begin_browser_command()

    try:
        assert research.create_tab("https://example.com") == target
        assert research.current_browser_target_id() == "opened-target"

        response = Mock()
        response.json.return_value = [target]
        monkeypatch.setattr(research.requests, "get", Mock(return_value=response))
        connection = Mock()
        monkeypatch.setattr(
            research,
            "CDPConnection",
            Mock(return_value=connection),
        )

        assert research.connect_active_page() is connection
        research.CDPConnection.assert_called_once_with(
            target["webSocketDebuggerUrl"]
        )
    finally:
        research.end_browser_command(command_token)


def test_connect_uses_tracked_target_not_target_list_order(monkeypatch):
    selected = {
        "id": "selected",
        "type": "page",
        "url": "https://selected.example",
        "webSocketDebuggerUrl": "ws://selected",
    }
    other = {
        "id": "other",
        "type": "page",
        "url": "https://other.example",
        "webSocketDebuggerUrl": "ws://other",
    }
    response = Mock()
    response.json.return_value = [other, selected]
    monkeypatch.setattr(research, "ensure_research_chrome", Mock(return_value=True))
    monkeypatch.setattr(research.requests, "get", Mock(return_value=response))
    connection = Mock()
    monkeypatch.setattr(
        research,
        "CDPConnection",
        Mock(return_value=connection),
    )
    research._remember_browser_target("selected")

    assert research.connect_active_page() is connection
    research.CDPConnection.assert_called_once_with("ws://selected")


def test_unselected_blank_and_multiple_tabs_fail_without_guessing(monkeypatch):
    response = Mock()
    response.json.return_value = [
        {
            "id": "blank",
            "type": "page",
            "url": "about:blank",
            "webSocketDebuggerUrl": "ws://blank",
        },
        {
            "id": "first",
            "type": "page",
            "url": "https://first.example",
            "webSocketDebuggerUrl": "ws://first",
        },
        {
            "id": "second",
            "type": "page",
            "url": "https://second.example",
            "webSocketDebuggerUrl": "ws://second",
        },
    ]
    monkeypatch.setattr(research, "ensure_research_chrome", Mock(return_value=True))
    monkeypatch.setattr(research.requests, "get", Mock(return_value=response))

    with pytest.raises(RuntimeError, match="none is selected"):
        research.connect_active_page()

    response.json.return_value = [response.json.return_value[0]]

    with pytest.raises(RuntimeError, match="No Flow-managed website tab"):
        research.connect_active_page()


def test_closed_selected_tab_fails_without_falling_back(monkeypatch):
    response = Mock()
    response.json.return_value = [
        {
            "id": "other",
            "type": "page",
            "url": "https://other.example",
            "webSocketDebuggerUrl": "ws://other",
        },
    ]
    monkeypatch.setattr(research, "ensure_research_chrome", Mock(return_value=True))
    monkeypatch.setattr(research.requests, "get", Mock(return_value=response))
    research._remember_browser_target("closed")

    with pytest.raises(RuntimeError, match="tab was closed"):
        research.connect_active_page()

    assert research.current_browser_target_id() is None


def test_tab_listing_connection_failure_is_actionable(monkeypatch):
    monkeypatch.setattr(research, "ensure_research_chrome", Mock(return_value=True))
    monkeypatch.setattr(
        research.requests,
        "get",
        Mock(side_effect=research.requests.ConnectionError("refused")),
    )

    with pytest.raises(RuntimeError, match="Could not list Flow Chrome tabs"):
        research.connect_active_page()


def test_selected_tab_websocket_failure_is_actionable(monkeypatch):
    response = Mock()
    response.json.return_value = [
        {
            "id": "selected",
            "type": "page",
            "url": "https://selected.example",
            "webSocketDebuggerUrl": "ws://selected",
        },
    ]
    monkeypatch.setattr(research, "ensure_research_chrome", Mock(return_value=True))
    monkeypatch.setattr(research.requests, "get", Mock(return_value=response))
    monkeypatch.setattr(
        research,
        "CDPConnection",
        Mock(side_effect=OSError("connection refused")),
    )
    research._remember_browser_target("selected")

    with pytest.raises(RuntimeError, match="Could not connect to the selected"):
        research.connect_active_page()

    assert research.current_browser_target_id() is None


def test_single_website_tab_is_selected_deterministically(monkeypatch):
    response = Mock()
    response.json.return_value = [
        {
            "id": "blank",
            "type": "page",
            "url": "about:blank",
            "webSocketDebuggerUrl": "ws://blank",
        },
        {
            "id": "website",
            "type": "page",
            "url": "https://website.example",
            "webSocketDebuggerUrl": "ws://website",
        },
    ]
    monkeypatch.setattr(research, "ensure_research_chrome", Mock(return_value=True))
    monkeypatch.setattr(research.requests, "get", Mock(return_value=response))
    connection = Mock()
    monkeypatch.setattr(
        research,
        "CDPConnection",
        Mock(return_value=connection),
    )

    assert research.connect_active_page() is connection
    assert research.current_browser_target_id() == "website"
    research.CDPConnection.assert_called_once_with("ws://website")


def test_matching_selected_tab_is_reused_without_duplicate_tab(monkeypatch):
    target = {
        "id": "youtube",
        "type": "page",
        "url": "https://www.youtube.com/",
        "webSocketDebuggerUrl": "ws://youtube",
    }
    monkeypatch.setattr(research, "_get_flow_page_targets", lambda: [target])
    monkeypatch.setattr(research, "create_tab", Mock(side_effect=AssertionError(
        "a duplicate tab should not be created"
    )))
    connection = Mock()
    monkeypatch.setattr(research, "CDPConnection", Mock(return_value=connection))
    research._remember_browser_target("youtube")

    assert research.navigate_or_create_url_tab(
        "https://www.youtube.com/results"
    )["id"] == "youtube"


def test_matching_selected_tab_navigation_uses_exact_target(monkeypatch):
    target = {
        "id": "wikipedia",
        "type": "page",
        "url": "https://www.wikipedia.org/",
        "webSocketDebuggerUrl": "ws://wikipedia",
    }
    monkeypatch.setattr(research, "_get_flow_page_targets", lambda: [target])
    connection = Mock()
    monkeypatch.setattr(research, "CDPConnection", Mock(return_value=connection))
    research._remember_browser_target("wikipedia")

    result = research.navigate_or_create_url_tab(
        "https://en.wikipedia.org/wiki/Python"
    )

    assert result["id"] == "wikipedia"
    assert research.CDPConnection.call_args.args == ("ws://wikipedia",)
    assert any(
        call.args[0] == "Page.navigate"
        for call in connection.command.call_args_list
    )


def test_unrelated_selected_tab_is_not_hijacked(monkeypatch):
    target = {
        "id": "github",
        "type": "page",
        "url": "https://github.com/",
        "webSocketDebuggerUrl": "ws://github",
    }
    monkeypatch.setattr(research, "_get_flow_page_targets", lambda: [target])
    create = Mock(return_value={"id": "youtube"})
    monkeypatch.setattr(research, "create_tab", create)
    research._remember_browser_target("github")

    assert research.navigate_or_create_url_tab(
        "https://www.youtube.com/"
    ) == {"id": "youtube"}
    create.assert_called_once_with("https://www.youtube.com/")


def test_duplicate_navigation_is_skipped_when_url_already_loaded(monkeypatch):
    target = {
        "id": "youtube",
        "type": "page",
        "url": "https://www.youtube.com/",
        "webSocketDebuggerUrl": "ws://youtube",
    }
    monkeypatch.setattr(research, "_get_flow_page_targets", lambda: [target])
    monkeypatch.setattr(
        research,
        "CDPConnection",
        Mock(side_effect=AssertionError("navigation should be skipped")),
    )
    research._remember_browser_target("youtube")

    assert research.navigate_or_create_url_tab(
        "https://www.youtube.com/"
    )["id"] == "youtube"
