import json

import pytest

from backend import brain, research, tools


def _candidate(**overrides):
    candidate = {
        "token": "field-0",
        "tag": "input",
        "type": "text",
        "role": "textbox",
        "accessible_name": "",
        "label": "",
        "aria_label": "",
        "placeholder": "",
        "name": "",
        "id": "",
        "autocomplete": "",
        "form": {},
        "buttons": [],
    }
    candidate.update(overrides)
    return candidate


@pytest.mark.parametrize(
    "candidate",
    [
        _candidate(label="Search courses"),
        _candidate(placeholder="Search documentation"),
        _candidate(aria_label="Search this website"),
        _candidate(role="searchbox"),
        _candidate(type="search"),
        _candidate(name="search_query"),
        _candidate(name="searchQuery"),
        _candidate(form={"role": "search"}),
    ],
)
def test_search_candidates_use_semantic_metadata(candidate):
    status, selected = research._choose_search_candidate([candidate])

    assert status == "selected"
    assert selected is candidate


def test_multiple_candidates_choose_strongest_semantic_match():
    generic = _candidate(token="field-generic", label="Keywords")
    explicit = _candidate(token="field-search", label="Search courses")

    status, selected = research._choose_search_candidate([generic, explicit])

    assert status == "selected"
    assert selected is explicit


def test_equally_plausible_fields_are_reported_as_ambiguous():
    first = _candidate(token="field-one", placeholder="Search")
    second = _candidate(token="field-two", placeholder="Search")

    status, selected = research._choose_search_candidate([first, second])

    assert status == "ambiguous"
    assert selected is None


@pytest.mark.parametrize(
    "candidate",
    [
        _candidate(type="password"),
        _candidate(sensitive=True),
        _candidate(autocomplete="one-time-code"),
        _candidate(name="cc-number"),
        _candidate(aria_label="Email address"),
        _candidate(name="username"),
        _candidate(label="Account search"),
        _candidate(form={"contact_related": True}),
        _candidate(form={"account_related": True}),
        _candidate(form={"has_email_and_message": True}),
    ],
)
def test_sensitive_account_and_contact_fields_are_excluded(candidate):
    status, selected = research._choose_search_candidate([candidate])

    assert status == "not_found"
    assert selected is None


def test_search_button_is_selected_only_when_semantically_identifiable():
    buttons = [
        {"token": "cancel", "label": "Cancel", "type": "button"},
        {"token": "submit", "label": "", "type": "submit"},
        {"token": "search", "label": "Search", "type": "button"},
    ]

    assert research._choose_search_button(buttons) == buttons[2]
    assert research._choose_search_button([
        {"token": "one", "label": "Search"},
        {"token": "two", "label": "Search"},
    ]) is None


def _state(**overrides):
    state = {
        "url": "https://example.test/catalog",
        "title": "Catalog",
        "ready_state": "complete",
        "body_hash": "body-before",
        "body_length": 100,
        "results_hash": "results-before",
        "result_count": 0,
        "search_url": False,
        "query_in_url": False,
        "query_in_body": False,
        "query_in_title": False,
    }
    state.update(overrides)
    return state


class MockSearchConnection:
    def __init__(self, candidates=None, before=None, states=None, button=True):
        self.candidates = candidates if candidates is not None else [
            _candidate(
                type="search",
                label="Search the catalog",
                buttons=(
                    [{"token": "button-0", "label": "Search", "type": "submit"}]
                    if button else []
                ),
            )
        ]
        self.before = before or _state()
        self.states = list(states or [])
        self.last_state = self.before
        self.commands = []
        self.expressions = []
        self.closed = False
        self.focus_result = True
        self.button_coordinates = '{"x": 20, "y": 30}'
        self.fail_on = None

    def command(self, method, params=None):
        self.commands.append((method, params or {}))

        if self.fail_on == method:
            raise RuntimeError(f"simulated {method} failure")

        return {}

    def evaluate(self, expression):
        self.expressions.append(expression)

        if "FLOW_NATIVE_SEARCH_INSPECTION" in expression:
            return json.dumps({
                "state": self.before,
                "candidates": self.candidates,
            })

        if "FLOW_NATIVE_SEARCH_FOCUS" in expression:
            return self.focus_result

        if "FLOW_NATIVE_SEARCH_BUTTON" in expression:
            return self.button_coordinates

        if "FLOW_NATIVE_SEARCH_STATE" in expression:
            if self.fail_on == "state":
                raise RuntimeError("simulated CDP disconnect")
            if self.states:
                self.last_state = self.states.pop(0)
            return json.dumps(self.last_state)

        if "FLOW_NATIVE_SEARCH_CLEANUP" in expression:
            return True

        raise AssertionError("Unexpected browser evaluation")

    def close(self):
        self.closed = True


def _run_search(monkeypatch, connection, query="machine learning", timeout=0.01):
    monkeypatch.setattr(
        research,
        "connect_active_page",
        lambda: connection,
    )
    return research.search_current_page(query, timeout=timeout)


def test_search_entry_uses_cdp_text_insertion_and_enter_key(monkeypatch):
    connection = MockSearchConnection(button=False)

    outcome = _run_search(monkeypatch, connection)

    assert outcome["status"] == "search_attempted_unverified"
    assert ("Input.insertText", {"text": "machine learning"}) in connection.commands
    assert any(
        method == "Input.dispatchKeyEvent" and params.get("key") == "Enter"
        for method, params in connection.commands
    )
    assert all("el.value" not in expression for expression in connection.expressions)
    assert connection.closed


def test_search_uses_associated_search_button_when_available(monkeypatch):
    after = _state(
        url="https://example.test/search?q=machine+learning",
        title="Search results",
        ready_state="complete",
        body_hash="body-after",
        results_hash="results-after",
        result_count=2,
        search_url=True,
        query_in_url=True,
    )
    connection = MockSearchConnection(states=[after])

    outcome = _run_search(monkeypatch, connection)

    assert outcome["status"] == "search_completed"
    assert "search_results_navigation" in outcome["evidence"]
    assert any(
        method == "Input.dispatchMouseEvent"
        for method, _params in connection.commands
    )
    assert not any(
        method == "Input.dispatchKeyEvent" and params.get("key") == "Enter"
        for method, params in connection.commands
    )


def test_react_style_search_uses_input_insert_text_not_dom_value_assignment(
    monkeypatch,
):
    connection = MockSearchConnection(button=False)

    _run_search(monkeypatch, connection)

    assert any(method == "Input.insertText" for method, _params in connection.commands)
    assert not any(
        "element.value =" in expression or "input.value =" in expression
        for expression in connection.expressions
    )
    assert "el.value" not in research._NATIVE_SEARCH_INSPECTION_SCRIPT
    assert "element.value" not in research._NATIVE_SEARCH_INSPECTION_SCRIPT


def test_traditional_search_navigation_is_verified(monkeypatch):
    after = _state(
        url="https://example.test/search?q=machine+learning",
        ready_state="complete",
        search_url=True,
        query_in_url=True,
    )
    connection = MockSearchConnection(states=[after])

    outcome = _run_search(monkeypatch, connection)

    assert outcome["status"] == "search_completed"
    assert "search_results_navigation" in outcome["evidence"]


def test_spa_results_update_is_verified_without_url_change(monkeypatch):
    after = _state(
        results_hash="new-results",
        result_count=4,
    )
    connection = MockSearchConnection(states=[after])

    outcome = _run_search(monkeypatch, connection)

    assert outcome["status"] == "search_completed"
    assert "search_results_content_changed" in outcome["evidence"]


def test_search_page_content_change_is_verified_when_query_appears(monkeypatch):
    after = _state(
        body_hash="body-after",
        body_length=140,
        query_in_body=True,
    )
    connection = MockSearchConnection(states=[after])

    outcome = _run_search(monkeypatch, connection)

    assert outcome["status"] == "search_completed"
    assert "search_page_content_changed" in outcome["evidence"]


def test_unverified_submission_is_not_reported_as_success(monkeypatch):
    connection = MockSearchConnection()

    outcome = _run_search(monkeypatch, connection)

    assert outcome["status"] == "search_attempted_unverified"
    assert outcome["status"] != "search_completed"


def test_navigation_that_does_not_finish_returns_timeout(monkeypatch):
    after = _state(
        url="https://example.test/search?q=machine+learning",
        ready_state="loading",
        search_url=True,
        query_in_url=True,
    )
    connection = MockSearchConnection(states=[after])

    outcome = _run_search(monkeypatch, connection)

    assert outcome["status"] == "navigation_timeout"


def test_browser_disconnect_during_verification_is_not_a_navigation_success(
    monkeypatch,
):
    connection = MockSearchConnection(button=False)
    connection.fail_on = "state"

    outcome = _run_search(monkeypatch, connection)

    assert outcome["status"] == "browser_error"
    assert "simulated CDP disconnect" in outcome["error"]


def test_missing_search_field_is_reported(monkeypatch):
    connection = MockSearchConnection(candidates=[])

    outcome = _run_search(monkeypatch, connection)

    assert outcome["status"] == "search_field_not_found"


def test_ambiguous_search_fields_are_reported_without_submission(monkeypatch):
    connection = MockSearchConnection(candidates=[
        _candidate(token="field-one", type="search"),
        _candidate(token="field-two", type="search"),
    ])

    outcome = _run_search(monkeypatch, connection)

    assert outcome["status"] == "ambiguous_search_field"
    assert not any(method == "Input.insertText" for method, _ in connection.commands)


def test_failed_text_entry_is_reported_as_submission_failure(monkeypatch):
    connection = MockSearchConnection(button=False)
    connection.fail_on = "Input.insertText"

    outcome = _run_search(monkeypatch, connection)

    assert outcome["status"] == "search_submission_failed"
    assert "simulated Input.insertText failure" in outcome["error"]


def test_stale_selected_target_is_reported_as_browser_error(monkeypatch):
    monkeypatch.setattr(
        research,
        "connect_active_page",
        lambda: (_ for _ in ()).throw(RuntimeError("selected tab was closed")),
    )

    outcome = research.search_current_page("machine learning", timeout=0.01)

    assert outcome["status"] == "browser_error"
    assert "selected tab was closed" in outcome["error"]


def test_native_search_uses_the_command_scoped_flow_tab(monkeypatch):
    previous_target = research.current_browser_target_id()
    token = research.begin_browser_command()
    research._remember_browser_target("command-target")
    connection = MockSearchConnection(button=False)
    selected_targets = []

    def connect_selected():
        selected_targets.append(research.current_browser_target_id())
        return connection

    monkeypatch.setattr(research, "connect_active_page", connect_selected)

    try:
        research.search_current_page("machine learning", timeout=0.01)
    finally:
        research.end_browser_command(token)
        with research._target_state_lock:
            research._last_target_id = previous_target

    assert selected_targets == ["command-target"]


def test_tool_execution_preserves_native_search_status(monkeypatch):
    monkeypatch.setattr(
        tools,
        "search_current_page",
        lambda _query: {
            "status": "search_attempted_unverified",
            "message": "Results could not be verified.",
        },
    )

    result = tools.execute_tool_result(
        "search_current_page",
        {"query": "machine learning"},
    )

    assert result.status == "partial"
    assert result.data["status"] == "search_attempted_unverified"
    assert "search_attempted_unverified" in result.message


def test_verified_native_search_is_the_only_success_status(monkeypatch):
    monkeypatch.setattr(
        tools,
        "search_current_page",
        lambda _query: {
            "status": "search_completed",
            "message": "Search results were verified.",
            "evidence": ["search_results_navigation"],
        },
    )

    result = tools.execute_tool_result(
        "search_current_page",
        {"query": "machine learning"},
    )

    assert result.status == "success"
    assert result.data["status"] == "search_completed"
    assert "search_results_navigation" in result.message


def test_page_loading_timeout_has_a_distinct_status(monkeypatch):
    connection = MockSearchConnection(
        before=_state(
            url="about:blank",
            ready_state="loading",
        )
    )

    outcome = _run_search(monkeypatch, connection)

    assert outcome["status"] == "navigation_timeout"
    assert not any(
        method == "Input.insertText"
        for method, _params in connection.commands
    )


def test_website_requests_are_not_misrouted_to_google():
    assert brain.local_command_request(
        "Find machine learning courses on Coursera"
    ) is None
    assert brain.local_command_request(
        "Search artificial intelligence on Wikipedia"
    ) is None

    current_site = brain.local_command_request(
        "Search this website for machine learning"
    )
    assert current_site == [
        ("search_current_page", {"query": "machine learning"})
    ]

    assert brain.direct_research_request(
        "Find machine learning courses on Coursera"
    ) is None
    assert brain.direct_research_request(
        "Search React documentation on the official website"
    ) is None
    assert brain.direct_research_request(
        "Search for this topic on the website currently open"
    ) is None
    assert brain.local_command_request(
        "Search Wikipedia for artificial intelligence"
    ) is None
    assert brain.direct_research_request(
        "Search Wikipedia for artificial intelligence"
    ) is None


def test_youtube_local_command_uses_native_search_interface():
    actions = brain.local_command_request(
        "Open YouTube and search Python tutorials"
    )

    assert actions == [
        ("open_url", {"url": brain.WEBSITES["youtube"]}),
        ("search_current_page", {"query": "Python tutorials"}),
    ]


def test_ai_tool_selection_keeps_named_site_search_out_of_research_mode(
    monkeypatch,
):
    selected_tool_sets = []

    def respond(_messages, available_tools):
        selected_tool_sets.append({
            tool["function"]["name"] for tool in available_tools
        })
        return "TestProvider", {
            "choices": [{
                "message": {
                    "content": (
                        '{"objective":"Search recent machine learning courses on Coursera",'
                        '"direct_response":"Ready to search the selected site.",'
                        '"subtasks":[]}'
                    )
                }
            }]
        }

    monkeypatch.setattr(brain, "PROVIDERS", ["test"])
    monkeypatch.setattr(brain, "request_ai", respond)
    monkeypatch.setattr(brain, "log_performance", lambda *_args: None)

    response = brain.ask_skydive(
        "Search recent machine learning courses on Coursera"
    )

    assert response == "Ready to search the selected site."
    assert "search_current_page" in selected_tool_sets[0]


def test_native_site_intent_is_distinct_from_general_search():
    assert brain.is_native_website_search_request(
        "Search Python tutorials on YouTube"
    )
    assert brain.is_native_website_search_request(
        "Search this website for machine learning"
    )
    assert not brain.is_native_website_search_request(
        "Search the web for Python tutorials"
    )
    assert brain.should_defer_search_to_ai(
        "Search Wikipedia for artificial intelligence"
    )
    assert not brain.should_defer_search_to_ai(
        "Search the web for Python tutorials"
    )
