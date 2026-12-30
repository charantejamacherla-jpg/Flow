from unittest.mock import Mock

import pytest

from backend import brain, tools


def test_ai_tool_schemas_match_available_executors():
    schema_names = {
        definition["function"]["name"] for definition in brain.TOOLS
    }

    assert schema_names == set(tools.TOOL_EXECUTORS)
    assert schema_names == set(tools.TOOL_SUCCESS_PREFIXES)
    assert schema_names == set(brain.ALLOWED_TOOLS)
    assert "play_youtube" not in schema_names
    assert "play_youtube" not in brain.GENERAL_PROMPT


def test_missing_tool_returns_failed_result():
    result = tools.execute_tool_result("missing_tool", {})

    assert result.status == "failed"
    assert result.error == result.message
    assert "not registered" in result.message


def test_invalid_arguments_return_failed_result():
    result = tools.execute_tool_result("open_url", [])

    assert result.status == "failed"
    assert result.message == "Error: Tool arguments must be an object."


def test_invalid_ai_tool_arguments_are_rejected_before_execution():
    with pytest.raises(ValueError, match="malformed JSON"):
        brain.validate_tool_call(
            {
                "function": {
                    "name": "open_url",
                    "arguments": '{"url":',
                }
            },
            brain.ALLOWED_TOOLS,
        )

    with pytest.raises(ValueError, match="missing required argument"):
        brain.validate_tool_call(
            {
                "function": {
                    "name": "open_url",
                    "arguments": {},
                }
            },
            brain.ALLOWED_TOOLS,
        )


def test_successful_tool_execution_preserves_message_and_data(monkeypatch):
    monkeypatch.setitem(
        tools.TOOL_EXECUTORS,
        "open_url",
        lambda _arguments: "Opened in Flow Chrome: https://example.com",
    )

    result = tools.execute_tool_result(
        "open_url",
        {"url": "https://example.com"},
    )

    assert result.status == "success"
    assert result.message == "Opened in Flow Chrome: https://example.com"
    assert result.data == result.message
    assert result.error is None


def test_legacy_tool_entry_point_returns_compatible_message(monkeypatch):
    message = "Opened in Flow Chrome: https://example.com"
    monkeypatch.setitem(
        tools.TOOL_EXECUTORS,
        "open_url",
        lambda _arguments: message,
    )

    assert tools.execute_tool(
        "open_url",
        {"url": "https://example.com"},
    ) == message


def test_failed_tool_execution_does_not_look_successful(monkeypatch):
    monkeypatch.setitem(
        tools.TOOL_EXECUTORS,
        "open_url",
        lambda _arguments: "Error: Chrome CDP is unavailable.",
    )

    result = tools.execute_tool_result(
        "open_url",
        {"url": "https://example.com"},
    )

    assert result.status == "failed"
    assert result.error == result.message


def test_unrecognized_executor_response_fails_closed(monkeypatch):
    monkeypatch.setitem(
        tools.TOOL_EXECUTORS,
        "open_url",
        lambda _arguments: "Browser connection failure.",
    )

    result = tools.execute_tool_result(
        "open_url",
        {"url": "https://example.com"},
    )

    assert result.status == "failed"
    assert result.error == "Browser connection failure."


def test_unexpected_tool_exception_is_reported(monkeypatch):
    def fail(_arguments):
        raise RuntimeError("connection refused")

    monkeypatch.setitem(tools.TOOL_EXECUTORS, "open_url", fail)

    result = tools.execute_tool_result(
        "open_url",
        {"url": "https://example.com"},
    )

    assert result.status == "failed"
    assert "connection refused" in result.error


def test_timeout_has_actionable_failure_result(monkeypatch):
    def timeout(_arguments):
        raise TimeoutError("CDP handshake")

    monkeypatch.setitem(tools.TOOL_EXECUTORS, "open_url", timeout)

    result = tools.execute_tool_result(
        "open_url",
        {"url": "https://example.com"},
    )

    assert result.status == "failed"
    assert "timed out" in result.message
    assert "CDP handshake" in result.error


def test_uncertain_application_launch_is_reported_as_partial(monkeypatch):
    monkeypatch.setitem(
        tools.TOOL_EXECUTORS,
        "open_app",
        lambda _arguments: (
            "Chrome launched, but its window was not found."
        ),
    )

    result = tools.execute_tool_result(
        "open_app",
        {"app_name": "chrome"},
    )

    assert result.status == "partial"
    assert result.data == result.message
    assert result.error


def test_combining_partial_result_preserves_its_data_and_error():
    action_result = tools.ExecutionResult(
        "partial",
        "Chrome launched, but its window was not found.",
        data="Chrome was launched",
        error="Window could not be confirmed.",
    )

    combined = tools.combine_execution_results([action_result])

    assert combined.status == "partial"
    assert combined.data == ["Chrome was launched"]
    assert combined.error == "Window could not be confirmed."


def test_sequential_actions_stop_and_preserve_partial_completion(monkeypatch):
    outcomes = [
        tools.ExecutionResult("success", "Opened Chrome", data="Chrome"),
        tools.ExecutionResult("failed", "Error: URL could not open.", error="CDP"),
        tools.ExecutionResult("success", "Should not run"),
    ]
    mock_execute = Mock(side_effect=outcomes)
    monkeypatch.setattr(brain, "execute_tool_result", mock_execute)

    result = brain.execute_local_actions_result([
        ("open_app", {"app_name": "chrome"}),
        ("open_url", {"url": "https://example.com"}),
        ("capture_screen", {}),
    ])

    assert result.status == "partial"
    assert result.data == ["Chrome"]
    assert "Opened Chrome" in result.message
    assert "Error: URL could not open." in result.message
    assert mock_execute.call_count == 2


def test_ai_action_sequence_stops_after_failure_and_keeps_partial_result(
    monkeypatch,
):
    actions_response = {
        "choices": [{
            "message": {
                "content": (
                    '{"actions": ['
                    '{"tool": "open_url", "arguments": {"url": "https://example.com"}},'
                    '{"tool": "open_app", "arguments": {"app_name": "chrome"}},'
                    '{"tool": "capture_screen", "arguments": {}}'
                    ']}'
                )
            }
        }]
    }
    outcomes = [
        tools.ExecutionResult("success", "Opened example", data="example"),
        tools.ExecutionResult("failed", "Error: Chrome is unavailable.", error="CDP"),
        tools.ExecutionResult("success", "Should not run"),
    ]
    mock_execute = Mock(side_effect=outcomes)
    monkeypatch.setattr(brain, "PROVIDERS", ["test"])
    monkeypatch.setattr(brain, "local_command_request", lambda _message: None)
    monkeypatch.setattr(brain, "direct_research_request", lambda _message: None)
    monkeypatch.setattr(
        brain,
        "request_ai",
        Mock(side_effect=[("TestProvider", actions_response), ("TestProvider", {"choices": [{"message": {"content": "Completed actions: Opened example. Error: Chrome is unavailable. The remaining action was not executed."}}]})]),
    )
    monkeypatch.setattr(brain, "execute_tool_result", mock_execute)
    monkeypatch.setattr(brain, "log_performance", lambda *_args: None)

    response = brain.ask_skydive("perform a sequence")

    assert "Completed actions:" in response
    assert "Opened example" in response
    assert "Error: Chrome is unavailable." in response
    assert mock_execute.call_count == 2


def test_request_ai_falls_back_when_first_provider_truncates(monkeypatch):
    class MockResponse:
        status_code = 200

        def __init__(self, content, finish_reason):
            self.content = content
            self.finish_reason = finish_reason

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [{
                    "message": {"content": self.content},
                    "finish_reason": self.finish_reason,
                }]
            }

    calls = []

    class MockSession:
        def post(self, url, **_kwargs):
            calls.append(url)
            if url == "https://groq.test":
                return MockResponse('{"partial":', "length")
            return MockResponse('{"complete": true}', "stop")

    monkeypatch.setattr(
        brain,
        "PROVIDERS",
        [
            {
                "name": "Groq",
                "key": "test-key",
                "model": "test-model",
                "url": "https://groq.test",
            },
            {
                "name": "OpenRouter",
                "key": "test-key",
                "model": "test-model",
                "url": "https://openrouter.test",
            },
        ],
    )
    monkeypatch.setattr(brain, "get_session", lambda: MockSession())

    provider, data = brain.request_ai([], [])

    assert provider == "OpenRouter"
    assert data["choices"][0]["finish_reason"] == "stop"
    assert calls == ["https://groq.test", "https://openrouter.test"]


def test_local_youtube_search_command_uses_native_search():
    actions = brain.local_command_request(
        "Open YouTube and search Python tutorials"
    )

    assert actions == [
        ("open_url", {"url": brain.WEBSITES["youtube"]}),
        ("search_current_page", {"query": "Python tutorials"}),
    ]


def test_youtube_play_command_fails_explicitly_without_advertising_tool():
    actions = brain.local_command_request("Play Python tutorials on YouTube")

    assert actions == [
        ("play_youtube", {"query": "Python tutorials"})
    ]

    result = brain.execute_local_actions_result(actions)

    assert result.status == "failed"
    assert "playback is not currently supported" in result.message
