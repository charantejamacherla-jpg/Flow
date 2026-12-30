import pytest

from backend.contracts import (
    PermissionClassification,
    PermissionPolicy,
    ToolCategory,
    ToolDefinition,
)
from backend.tool_registry import (
    ToolRegistry,
    ToolRegistrationError,
    UnknownToolError,
)
from backend import cancellation, tools


def _test_definition(
    name="test_tool",
    category=ToolCategory.SYSTEM,
    permission=PermissionClassification.READ_ONLY,
    executor=None,
    success_prefixes=("SUCCESS:",),
):
    return ToolDefinition(
        name=name,
        description="A test tool.",
        parameter_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "count": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5,
                },
            },
            "required": ["query"],
        },
        category=category,
        permission=permission,
        executor=executor or (lambda arguments: "SUCCESS:" + arguments["query"]),
        success_prefixes=success_prefixes,
        verification_required=True,
    )


def test_registration_lookup_and_duplicate_rejection():
    registry = ToolRegistry()
    definition = _test_definition()

    registry.register(definition)

    assert registry.lookup("test_tool") is definition
    assert "test_tool" in registry.get_names()

    with pytest.raises(ToolRegistrationError, match="already registered"):
        registry.register(definition)


def test_unknown_lookup_and_execution_fail_safely():
    registry = ToolRegistry()

    with pytest.raises(UnknownToolError, match="not registered"):
        registry.lookup("missing")

    result = registry.execute("missing", {})

    assert result.status == "failed"
    assert "not registered" in result.message
    assert result.error == result.message
    assert result.tool_name == "missing"


def test_schema_retrieval_is_openai_compatible():
    registry = ToolRegistry()
    registry.register(_test_definition())

    schemas = registry.get_schemas()

    assert schemas == [{
        "type": "function",
        "function": {
            "name": "test_tool",
            "description": "A test tool.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "count": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 5,
                    },
                },
                "required": ["query"],
            },
        },
    }]


def test_required_optional_and_invalid_parameters():
    registry = ToolRegistry()
    registry.register(_test_definition())

    with pytest.raises(ValueError, match="missing required"):
        registry.validate_parameters("test_tool", {})

    assert registry.validate_parameters(
        "test_tool",
        {"query": "hello", "count": 3},
    )["count"] == 3

    with pytest.raises(ValueError, match="Invalid argument"):
        registry.validate_parameters(
            "test_tool",
            {"query": "hello", "count": 9},
        )

    with pytest.raises(ValueError, match="expected an integer"):
        registry.validate_parameters(
            "test_tool",
            {"query": "hello", "count": True},
        )


def test_category_and_explicit_allowed_filtering():
    registry = ToolRegistry()
    registry.register(_test_definition(
        "research_test",
        category=ToolCategory.RESEARCH,
    ))
    registry.register(_test_definition(
        "browser_test",
        category=ToolCategory.BROWSER,
    ))

    research = registry.get_tools(categories=[ToolCategory.RESEARCH])
    allowed = registry.get_tools(allowed_names=["browser_test"])

    assert [tool.name for tool in research] == ["research_test"]
    assert [tool.name for tool in allowed] == ["browser_test"]
    assert [
        schema["function"]["name"]
        for schema in registry.get_schemas(
            categories=[ToolCategory.BROWSER],
            allowed_names=["browser_test"],
        )
    ] == ["browser_test"]


@pytest.mark.parametrize(
    ("classification", "expected"),
    [
        (PermissionClassification.READ_ONLY, PermissionPolicy.AUTOMATIC),
        (
            PermissionClassification.REVERSIBLE,
            PermissionPolicy.AUTOMATIC,
        ),
        (
            PermissionClassification.CONSEQUENTIAL,
            PermissionPolicy.APPROVAL_REQUIRED,
        ),
        (
            PermissionClassification.DESTRUCTIVE,
            PermissionPolicy.APPROVAL_REQUIRED,
        ),
    ],
)
def test_permission_policy_defaults_are_conservative(
    monkeypatch,
    classification,
    expected,
):
    monkeypatch.delenv(
        f"FLOW_PERMISSION_POLICY_{classification.name}",
        raising=False,
    )

    assert ToolRegistry().get_permission_policy(classification) == expected


@pytest.mark.parametrize(
    ("classification", "configured", "expected"),
    [
        (
            PermissionClassification.READ_ONLY,
            "approval_required",
            PermissionPolicy.APPROVAL_REQUIRED,
        ),
        (
            PermissionClassification.REVERSIBLE,
            "automatic",
            PermissionPolicy.AUTOMATIC,
        ),
        (
            PermissionClassification.CONSEQUENTIAL,
            "automatic",
            PermissionPolicy.AUTOMATIC,
        ),
        (
            PermissionClassification.DESTRUCTIVE,
            "automatic",
            PermissionPolicy.AUTOMATIC,
        ),
    ],
)
def test_permission_policy_accepts_custom_settings(
    monkeypatch,
    classification,
    configured,
    expected,
):
    monkeypatch.setenv(
        f"FLOW_PERMISSION_POLICY_{classification.name}",
        f"  {configured.upper()}  ",
    )

    assert ToolRegistry().get_permission_policy(classification) == expected


@pytest.mark.parametrize(
    ("classification", "expected"),
    [
        (
            PermissionClassification.READ_ONLY,
            PermissionPolicy.APPROVAL_REQUIRED,
        ),
        (
            PermissionClassification.REVERSIBLE,
            PermissionPolicy.AUTOMATIC,
        ),
        (
            PermissionClassification.CONSEQUENTIAL,
            PermissionPolicy.APPROVAL_REQUIRED,
        ),
        (
            PermissionClassification.DESTRUCTIVE,
            PermissionPolicy.APPROVAL_REQUIRED,
        ),
    ],
)
def test_invalid_permission_policy_falls_back_conservatively(
    monkeypatch,
    caplog,
    classification,
    expected,
):
    setting_name = f"FLOW_PERMISSION_POLICY_{classification.name}"
    monkeypatch.setenv(setting_name, "invalid-policy")

    assert (
        ToolRegistry().get_permission_policy(classification)
        == expected
    )
    assert setting_name in caplog.text


def test_permission_policy_does_not_change_tool_execution(monkeypatch):
    monkeypatch.setenv(
        "FLOW_PERMISSION_POLICY_CONSEQUENTIAL",
        "approval_required",
    )
    executions = []
    registry = ToolRegistry()
    registry.register(_test_definition(
        permission=PermissionClassification.CONSEQUENTIAL,
        executor=lambda arguments: (
            executions.append(arguments) or "SUCCESS:done"
        ),
    ))

    assert registry.get_permission_policy(
        PermissionClassification.CONSEQUENTIAL
    ) == PermissionPolicy.APPROVAL_REQUIRED
    assert registry.execute(
        "test_tool",
        {"query": "hello"},
    ).succeeded
    assert executions == [{"query": "hello"}]


def test_structured_success_failure_and_partial_results():
    registry = ToolRegistry()
    registry.register(_test_definition(
        executor=lambda arguments: "SUCCESS:" + arguments["query"],
    ))
    registry.register(_test_definition(
        name="failure",
        executor=lambda _arguments: "Error: unavailable",
    ))
    registry.register(_test_definition(
        name="partial",
        executor=lambda _arguments: tools.ExecutionResult(
            "partial",
            "Partially completed",
            data={"completed": True},
            error="Needs another step",
        ),
    ))

    success = registry.execute("test_tool", {"query": "hello"})
    failure = registry.execute("failure", {"query": "hello"})
    partial = registry.execute("partial", {"query": "hello"})

    assert success.status == "success"
    assert success.structured_output == "SUCCESS:hello"
    assert success.tool_name == "test_tool"
    assert success.verification["confirmed"] is True

    assert failure.status == "failed"
    assert failure.error == "Error: unavailable"
    assert failure.verification["confirmed"] is False

    assert partial.status == "partial"
    assert partial.data == {"completed": True}
    assert partial.error == "Needs another step"
    assert partial.tool_name == "partial"


def test_cancellation_propagates(monkeypatch):
    registry = ToolRegistry()
    execution = []
    registry.register(_test_definition(
        executor=lambda arguments: execution.append(arguments) or "SUCCESS:ok",
    ))
    command = cancellation.begin_command()

    try:
        command.cancel()
        result = registry.execute("test_tool", {"query": "hello"})
    finally:
        cancellation.finish_command(command)

    assert result.status == "failed"
    assert result.message == "Command cancelled."
    assert execution == []


def test_existing_registry_is_authoritative_and_filterable():
    assert tools.TOOL_EXECUTORS is __import__(
        "backend.tool_registry",
        fromlist=["TOOL_REGISTRY"],
    ).TOOL_REGISTRY.executors

    research = tools.TOOL_REGISTRY.get_tools(
        categories=[ToolCategory.RESEARCH],
    )
    browser_names = {
        tool.name
        for tool in tools.TOOL_REGISTRY.get_tools(
            categories=[ToolCategory.BROWSER],
        )
    }

    assert {tool.name for tool in research} == {"search_web", "read_webpage"}
    assert "open_url" in browser_names
    assert "search_web" not in browser_names
