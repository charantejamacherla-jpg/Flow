import json
import sys
import types
from unittest.mock import Mock

import pytest

from backend import cancellation
from backend.agents.boss import BossAgent
from backend.contracts import (
    PermissionClassification,
    ToolCategory,
    ToolDefinition,
    ToolResult,
)
from backend.plan import (
    PlanStatus,
    PlanValidationError,
    Subtask,
    TaskPlan,
    TaskStatus,
    validate_plan,
)
from backend.tool_registry import ToolRegistry


@pytest.fixture(autouse=True)
def mock_tool_result_combiner(monkeypatch):
    module = types.ModuleType("backend.tools")

    def combine(results):
        results = list(results)
        if not results:
            return ToolResult("success", "", data=[])
        successes = [result for result in results if result.succeeded]
        failed = next(
            (result for result in results if not result.succeeded),
            None,
        )
        if failed is not None:
            message = failed.message
            if successes:
                message = (
                    "Completed actions:\n"
                    + "\n".join(f"- {result.message}" for result in successes)
                    + f"\nAction stopped: {failed.message}"
                )
            data = [result.data for result in successes]
            if failed.data is not None:
                data.append(failed.data)
            return ToolResult(
                "partial" if successes else failed.status,
                message,
                data=data,
                error=failed.error,
            )
        status = (
            "partial"
            if any(result.status == "partial" for result in results)
            else "success"
        )
        return ToolResult(
            status,
            "\n".join(result.message for result in results),
            data=[result.data for result in results],
        )

    module.combine_execution_results = combine
    monkeypatch.setitem(sys.modules, "backend.tools", module)


def _test_registry():
    registry = ToolRegistry()
    registry.register(ToolDefinition(
        "search_web",
        "Search the web.",
        {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        ToolCategory.RESEARCH,
        PermissionClassification.READ_ONLY,
        lambda arguments: "GOOGLE SEARCH:" + arguments["query"],
        success_prefixes=("GOOGLE SEARCH:",),
        verification_required=True,
    ))
    registry.register(ToolDefinition(
        "open_url",
        "Open a URL.",
        {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
        ToolCategory.BROWSER,
        PermissionClassification.REVERSIBLE,
        lambda arguments: "Opened in Flow Chrome:" + arguments["url"],
        success_prefixes=("Opened in Flow Chrome:",),
        verification_required=True,
    ))
    return registry


def _provider_for_plan(
    payload,
    final_content=None,
    assessment_content=None,
):
    calls = []

    def provider(_messages, _tools):
        calls.append(_tools)
        if len(calls) == 1:
            content = payload if isinstance(payload, str) else json.dumps(payload)
        elif assessment_content is not None and len(calls) == 2:
            content = assessment_content
        else:
            content = final_content or "Final response based on verified results."
        return "TestProvider", {
            "choices": [{"message": {"content": content}}]
        }

    return provider, calls


def test_natural_language_plan_is_parsed_and_validated():
    registry = _test_registry()
    provider, _ = _provider_for_plan({
        "objective": "Compare Python resources",
        "subtasks": [{
            "id": "research",
            "objective": "Search Python resources",
            "specialist": "research",
            "allowed_tools": ["search_web"],
            "dependencies": [],
            "actions": [{
                "tool": "search_web",
                "arguments": {"query": "best Python learning resources"},
            }],
            "max_attempts": 1,
        }],
    }, "Comparison complete.", json.dumps({
        "evidence_sufficient": True,
        "missing_information": "",
        "follow_up_actions": [],
    }))

    boss = BossAgent(provider, registry=registry)
    plan = boss.run("Research and compare Python learning resources")

    assert plan.status == PlanStatus.COMPLETED
    assert plan.subtasks[0].status == TaskStatus.COMPLETED
    assert plan.subtasks[0].result == ["GOOGLE SEARCH:best Python learning resources"]
    assert plan.final_response == "Comparison complete."


def test_no_tool_plan_uses_direct_response():
    registry = _test_registry()
    provider, _ = _provider_for_plan({
        "objective": "Answer a question",
        "direct_response": "Python was created by Guido van Rossum.",
        "subtasks": [],
    })

    boss = BossAgent(provider, registry=registry)
    plan = boss.run("Who created Python?")

    assert plan.status == PlanStatus.COMPLETED
    assert plan.subtasks == []
    assert plan.final_response == "Python was created by Guido van Rossum."


def test_plain_compatibility_response_is_no_tool():
    registry = _test_registry()
    provider, _ = _provider_for_plan(
        "Ready to search the selected site.",
    )

    boss = BossAgent(provider, registry=registry)
    with pytest.raises(ValueError, match="malformed JSON"):
        boss.create_plan("Search this website")


def test_malformed_model_output_is_rejected():
    registry = _test_registry()
    provider, _ = _provider_for_plan(
        "This is not a structured plan",
    )

    boss = BossAgent(provider, registry=registry)

    with pytest.raises(ValueError, match="malformed JSON"):
        boss.create_plan("Perform a task")


def test_invalid_plan_structure_has_distinct_diagnostic():
    registry = _test_registry()
    provider, _ = _provider_for_plan({
        "objective": "Invalid plan",
        "subtasks": "not a list",
    })

    with pytest.raises(ValueError, match="invalid plan: Plan subtasks must be a list"):
        BossAgent(provider, registry=registry).create_plan("Perform a task")


def test_unvalidated_plan_never_executes_tools():
    registry = _test_registry()
    provider, _ = _provider_for_plan({
        "objective": "Invalid plan",
        "subtasks": [{
            "id": "invalid",
            "objective": "Use an unknown tool",
            "specialist": "research",
            "allowed_tools": ["not_registered"],
            "dependencies": [],
            "actions": [{
                "tool": "not_registered",
                "arguments": {},
            }],
            "max_attempts": 1,
        }],
    })
    executions = []
    boss = BossAgent(
        provider,
        registry=registry,
        tool_executor=lambda *args: executions.append(args),
    )

    with pytest.raises(ValueError, match="invalid plan"):
        boss.run("Perform a task")

    assert executions == []


def test_invalid_action_arguments_prevent_any_plan_execution():
    registry = _test_registry()
    provider, _ = _provider_for_plan({
        "objective": "Search twice",
        "subtasks": [
            {
                "id": "valid",
                "objective": "First valid search",
                "specialist": "research",
                "allowed_tools": ["search_web"],
                "dependencies": [],
                "actions": [{
                    "tool": "search_web",
                    "arguments": {"query": "first query"},
                }],
                "max_attempts": 1,
            },
            {
                "id": "invalid",
                "objective": "Second invalid search",
                "specialist": "research",
                "allowed_tools": ["search_web"],
                "dependencies": [],
                "actions": [{
                    "tool": "search_web",
                    "arguments": {},
                }],
                "max_attempts": 1,
            },
        ],
    })
    executions = []
    boss = BossAgent(
        provider,
        registry=registry,
        tool_executor=lambda *args: executions.append(args),
    )

    with pytest.raises(ValueError, match="Invalid arguments for tool 'search_web'"):
        boss.run("Search twice")

    assert executions == []


def test_dependency_order_and_partial_completion():
    registry = _test_registry()
    provider, _ = _provider_for_plan({
        "objective": "Open and research",
        "subtasks": [
            {
                "id": "open",
                "objective": "Open documentation",
                "specialist": "computer",
                "allowed_tools": ["open_url"],
                "dependencies": [],
                "actions": [{
                    "tool": "open_url",
                    "arguments": {"url": "https://python.org"},
                }],
                "max_attempts": 1,
            },
            {
                "id": "search",
                "objective": "Search resources",
                "specialist": "research",
                "allowed_tools": ["search_web"],
                "dependencies": ["open"],
                "actions": [{
                    "tool": "search_web",
                    "arguments": {"query": "Python documentation"},
                }],
                "max_attempts": 1,
            },
        ],
    }, "Both task results were reported.")

    boss = BossAgent(provider, registry=registry)
    plan = boss.run("Open Python and research documentation")

    assert [task.id for task in plan.subtasks] == ["open", "search"]
    assert plan.status == PlanStatus.COMPLETED


def test_circular_dependency_rejection():
    registry = _test_registry()
    plan = TaskPlan(
        objective="Invalid",
        subtasks=[
            Subtask("one", "First", "computer", ["open_url"], ["two"]),
            Subtask("two", "Second", "computer", ["open_url"], ["one"]),
        ],
    )

    with pytest.raises(PlanValidationError, match="Circular dependency"):
        validate_plan(plan, registry)


@pytest.mark.parametrize(
    ("specialist", "tools"),
    [
        ("unknown", ["open_url"]),
        ("research", ["open_url"]),
        ("computer", ["search_web"]),
    ],
)
def test_invalid_specialist_or_tool_assignment(specialist, tools):
    registry = _test_registry()
    plan = TaskPlan(
        objective="Invalid",
        subtasks=[
            Subtask("task", "Invalid task", specialist, tools, []),
        ],
    )

    with pytest.raises(PlanValidationError):
        validate_plan(plan, registry)


def test_dependent_task_is_blocked_after_failure():
    registry = _test_registry()
    class FailingExecutor:
        def __call__(self, name, arguments):
            from backend.contracts import ToolResult
            return ToolResult(
                "failed",
                "Actual failure",
                tool_name=name,
                error="Actual failure",
            )

    calls = []
    def provider(_messages, _tools):
        calls.append(True)
        if len(calls) > 1:
            content = "Final failure report."
        else:
            content = json.dumps({
                "objective": "Failure chain",
                "subtasks": [
                    {
                        "id": "first",
                        "objective": "Fail",
                        "specialist": "computer",
                        "allowed_tools": ["open_url"],
                        "dependencies": [],
                        "actions": [{
                            "tool": "open_url",
                            "arguments": {"url": "bad"},
                        }],
                        "max_attempts": 1,
                    },
                    {
                        "id": "second",
                        "objective": "Blocked",
                        "specialist": "research",
                        "allowed_tools": ["search_web"],
                        "dependencies": ["first"],
                        "actions": [{
                            "tool": "search_web",
                            "arguments": {"query": "not run"},
                        }],
                        "max_attempts": 1,
                    },
                ],
            })
        return "TestProvider", {
            "choices": [{"message": {"content": content}}]
        }

    boss = BossAgent(
        provider,
        registry=registry,
        tool_executor=FailingExecutor(),
    )
    plan = boss.run("Failure chain")

    assert plan.status == PlanStatus.FAILED
    assert plan.subtasks[0].status == TaskStatus.FAILED
    assert plan.subtasks[1].status == TaskStatus.BLOCKED
    assert plan.subtasks[1].error.startswith(
        "Blocked by incomplete dependencies: first (failed)"
    )
    assert "Final failure report." in plan.final_response


def test_retry_limit_is_bounded():
    registry = _test_registry()
    plan_payload = {
        "objective": "Retry once",
        "subtasks": [{
            "id": "retry",
            "objective": "Retry search",
            "specialist": "research",
            "allowed_tools": ["search_web"],
            "dependencies": [],
            "actions": [{
                "tool": "search_web",
                "arguments": {"query": "test"},
            }],
            "max_attempts": 2,
        }],
    }
    calls = []

    def provider(_messages, _tools):
        calls.append(True)
        content = (
            "Final report."
            if len(calls) > 1
            else json.dumps(plan_payload)
        )
        return "TestProvider", {
            "choices": [{"message": {"content": content}}]
        }

    executions = []

    def failing_executor(name, arguments):
        executions.append((name, arguments))
        from backend.contracts import ToolResult
        return ToolResult(
            "failed",
            "Temporary failure",
            tool_name=name,
            error="Temporary failure",
        )

    boss = BossAgent(
        provider,
        registry=registry,
        tool_executor=failing_executor,
    )
    plan = boss.run("Retry search")

    assert len(executions) == 2
    assert plan.subtasks[0].attempts == 2
    assert plan.subtasks[0].status == TaskStatus.FAILED


def test_cancellation_stops_execution():
    registry = _test_registry()
    executions = []

    payload = {
        "objective": "Open and search",
        "subtasks": [{
            "id": "open",
            "objective": "Open Python",
            "specialist": "computer",
            "allowed_tools": ["open_url"],
            "dependencies": [],
            "actions": [{
                "tool": "open_url",
                "arguments": {"url": "https://python.org"},
            }],
            "max_attempts": 1,
        }],
    }

    def provider(_messages, _tools):
        return "TestProvider", {
            "choices": [{"message": {"content": json.dumps(payload)}}]
        }

    def executor(name, arguments):
        executions.append((name, arguments))
        from backend.contracts import ToolResult
        return ToolResult(
            "success",
            "Opened",
            tool_name=name,
        )

    command = cancellation.begin_command()
    command.cancel()
    boss = BossAgent(
        provider,
        registry=registry,
        tool_executor=executor,
    )
    plan = boss.run("Open Python", cancellation=command)
    cancellation.finish_command(command)

    assert plan.status == PlanStatus.CANCELLED
    assert executions == []
    assert plan.final_response == "Command cancelled."


def test_restricted_tool_subset_is_enforced():
    registry = _test_registry()
    plan = TaskPlan(
        objective="Unauthorized",
        subtasks=[
            Subtask(
                "task",
                "Read and search",
                "research",
                ["search_web"],
                [],
                [{"tool": "open_url", "arguments": {"url": "https://example.com"}}],
            ),
        ],
    )

    with pytest.raises(PlanValidationError, match="unauthorized tool"):
        validate_plan(plan, registry)


def _research_plan(objective="Research Python resources", dependencies=None):
    dependencies = dependencies or []
    return {
        "objective": objective,
        "subtasks": [
            {
                "id": "research",
                "objective": "Find Python learning resources",
                "specialist": "research",
                "allowed_tools": ["search_web"],
                "dependencies": [],
                "actions": [{
                    "tool": "search_web",
                    "arguments": {"query": "Python learning resources"},
                }],
                "max_attempts": 1,
            },
            *(
                [{
                    "id": "compare",
                    "objective": "Compare the findings",
                    "specialist": "research",
                    "allowed_tools": ["search_web"],
                    "dependencies": dependencies,
                    "actions": [{
                        "tool": "search_web",
                        "arguments": {"query": "Compare Python resources"},
                    }],
                    "max_attempts": 1,
                }]
                if dependencies
                else []
            ),
        ],
    }


class _MockExecutionBoss(BossAgent):
    def __init__(self, *args, results=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.results = results or {}
        self.executed = []

    def execute(self, task):
        self.executed.append(task.id)
        return self.results.get(
            task.id,
            ToolResult(
                "success",
                "Found evidence for " + task.objective,
                data={"finding": task.objective},
                tool_name="search_web",
                verification={"required": True, "confirmed": True},
            ),
        )


def test_partial_result_is_not_completed_and_blocks_dependents():
    registry = _test_registry()
    payload = _research_plan("Research and compare Python resources", ["research"])
    provider, _ = _provider_for_plan(payload, "The evidence is incomplete.")
    boss = _MockExecutionBoss(
        provider,
        registry=registry,
        results={
            "research": ToolResult(
                "partial",
                "Search found one source but was not verified.",
                data={"url": "https://example.org/python"},
                error="Search verification failed.",
                verification={"required": True, "confirmed": False},
            ),
        },
    )

    plan = boss.run("Research and compare Python resources")

    assert plan.subtasks[0].status == TaskStatus.PARTIAL
    assert plan.subtasks[0].result == {"url": "https://example.org/python"}
    assert plan.subtasks[1].status == TaskStatus.BLOCKED
    assert boss.executed == ["research"]
    assert plan.status == PlanStatus.BLOCKED


def test_unverified_success_is_not_completed_or_a_satisfied_dependency():
    registry = _test_registry()
    payload = _research_plan("Research and compare Python resources", ["research"])
    provider, _ = _provider_for_plan(payload, "Evidence could not be verified.")
    boss = _MockExecutionBoss(
        provider,
        registry=registry,
        results={
            "research": ToolResult(
                "success",
                "Search returned a result.",
                data={"result": "candidate"},
                verification={"required": True, "confirmed": False},
            ),
        },
    )

    plan = boss.run("Research and compare Python resources")

    assert plan.subtasks[0].status == TaskStatus.UNVERIFIED
    assert plan.subtasks[1].status == TaskStatus.BLOCKED
    assert boss.executed == ["research"]
    assert plan.status == PlanStatus.BLOCKED


def test_fully_successful_verified_task_is_completed():
    registry = _test_registry()
    provider, _ = _provider_for_plan(
        _research_plan(),
        "Python resources were found.",
    )
    boss = _MockExecutionBoss(provider, registry=registry)

    plan = boss.run("Research Python resources")

    assert plan.subtasks[0].status == TaskStatus.COMPLETED
    assert plan.status == PlanStatus.COMPLETED


def test_truncated_plan_gets_one_compact_recovery_attempt():
    registry = _test_registry()
    payload = _research_plan()
    calls = []

    def provider(messages, _tools):
        calls.append(messages)
        content = (
            '{"objective":'
            if len(calls) == 1
            else json.dumps(payload)
        )
        return "TestProvider", {
            "choices": [{
                "message": {"content": content},
                "finish_reason": "length" if len(calls) == 1 else "stop",
            }]
        }

    plan = BossAgent(provider, registry=registry).create_plan(
        "Research Python resources"
    )

    assert len(calls) == 2
    assert "complete replacement plan" in calls[1][-1]["content"]
    assert plan.subtasks[0].id == "research"


def test_repeated_truncation_is_rejected_after_bounded_recovery():
    registry = _test_registry()
    calls = []

    def provider(_messages, _tools):
        calls.append(True)
        return "TestProvider", {
            "choices": [{
                "message": {"content": '{"objective":'},
                "finish_reason": "length",
            }]
        }

    with pytest.raises(ValueError, match="still truncated after one recovery"):
        BossAgent(provider, registry=registry).create_plan(
            "Research Python resources"
        )
    assert len(calls) == 2


def test_insufficient_evidence_triggers_one_bounded_follow_up():
    registry = _test_registry()
    payload = _research_plan("Compare Python learning websites")
    responses = [
        json.dumps(payload),
        json.dumps({
            "evidence_sufficient": False,
            "missing_information": "Course structure and pricing.",
            "follow_up_actions": [{
                "tool": "search_web",
                "arguments": {"query": "Python course structure and pricing"},
            }],
        }),
        json.dumps({
            "evidence_sufficient": True,
            "missing_information": "",
            "follow_up_actions": [],
        }),
        "Based on the available sources, Site A is the best fit.",
    ]
    calls = []

    def provider(messages, _tools):
        calls.append(messages)
        return "TestProvider", {
            "choices": [{"message": {"content": responses.pop(0)}}]
        }

    boss = _MockExecutionBoss(provider, registry=registry)
    plan = boss.run("Compare Python learning websites")

    assert [task.id for task in plan.subtasks] == [
        "research",
        "research-follow-up",
    ]
    assert boss.executed == ["research", "research-follow-up"]
    assert len(calls) == 4
    assert plan.status == PlanStatus.COMPLETED
    assert "Site A" in plan.final_response


def test_simple_research_does_not_request_evidence_assessment():
    registry = _test_registry()
    provider, calls = _provider_for_plan(
        _research_plan("Research Python's history"),
        "Python was created in 1991.",
    )
    boss = _MockExecutionBoss(provider, registry=registry)

    plan = boss.run("Research Python's history")

    assert plan.status == PlanStatus.COMPLETED
    assert len(calls) == 2


def test_sufficient_evidence_does_not_schedule_follow_up():
    registry = _test_registry()
    provider, calls = _provider_for_plan(
        _research_plan("Compare Python and Java"),
        "Python and Java serve different learning goals.",
        json.dumps({
            "evidence_sufficient": True,
            "missing_information": "",
            "follow_up_actions": [],
        }),
    )
    boss = _MockExecutionBoss(provider, registry=registry)

    plan = boss.run("Compare Python and Java")

    assert len(plan.subtasks) == 1
    assert len(calls) == 3
    assert plan.status == PlanStatus.COMPLETED


def test_insufficient_evidence_without_follow_up_blocks_completion():
    registry = _test_registry()
    provider, _ = _provider_for_plan(
        _research_plan("Compare Python and Java"),
        "The evidence is incomplete.",
        json.dumps({
            "evidence_sufficient": False,
            "missing_information": "Course availability for beginners.",
            "follow_up_actions": [],
        }),
    )
    boss = _MockExecutionBoss(provider, registry=registry)

    plan = boss.run("Compare Python and Java")

    assert plan.subtasks[0].status == TaskStatus.COMPLETED
    assert plan.status == PlanStatus.BLOCKED
    assert "insufficient" in plan.final_response.lower()


def test_synthesis_receives_multiple_research_findings():
    registry = _test_registry()
    captured = []

    def provider(messages, _tools):
        captured.append(messages[1]["content"])
        return "TestProvider", {
            "choices": [{
                "message": {
                    "content": "Site A offers structured lessons; Site B is interactive."
                }
            }]
        }

    plan = TaskPlan(
        objective="Compare two Python learning sites and recommend one.",
        status=PlanStatus.COMPLETED,
        subtasks=[
            Subtask(
                "site-a",
                "Research Site A",
                "research",
                ["search_web"],
                result={"title": "Site A", "url": "https://a.example"},
                status=TaskStatus.COMPLETED,
            ),
            Subtask(
                "site-b",
                "Research Site B",
                "research",
                ["search_web"],
                result={"title": "Site B", "url": "https://b.example"},
                status=TaskStatus.COMPLETED,
            ),
        ],
    )

    response = BossAgent(provider, registry=registry).synthesize(plan)

    assert "Site A" in captured[0]
    assert "Site B" in captured[0]
    assert "recommend one" in captured[0]
    assert "structured lessons" in response


def test_synthesis_provider_failure_is_reported_as_incomplete():
    registry = _test_registry()

    def failed_provider(_messages, _tools):
        return None, "both providers unavailable"

    plan = TaskPlan(
        objective="Research Python resources",
        status=PlanStatus.COMPLETED,
        subtasks=[
            Subtask(
                "research",
                "Find resources",
                "research",
                ["search_web"],
                result={"source": "https://example.org"},
                status=TaskStatus.COMPLETED,
            ),
        ],
    )

    response = BossAgent(failed_provider, registry=registry).synthesize(plan)

    assert "Final synthesis failed" in response
    assert "not a completed answer" in response
    assert "https://example.org" in response
    assert plan.status == PlanStatus.BLOCKED


def test_cancellation_during_follow_up_prevents_follow_up_execution():
    registry = _test_registry()
    payload = _research_plan("Compare Python learning websites")
    calls = []
    command = cancellation.begin_command()

    def provider(_messages, _tools):
        calls.append(True)
        if len(calls) == 1:
            content = json.dumps(payload)
        else:
            command.cancel()
            content = json.dumps({
                "evidence_sufficient": False,
                "missing_information": "Pricing.",
                "follow_up_actions": [{
                    "tool": "search_web",
                    "arguments": {"query": "Python course pricing"},
                }],
            })
        return "TestProvider", {
            "choices": [{"message": {"content": content}}]
        }

    boss = _MockExecutionBoss(provider, registry=registry)
    plan = boss.run("Compare Python learning websites", cancellation=command)
    cancellation.finish_command(command)

    assert plan.status == PlanStatus.CANCELLED
    assert plan.final_response == "Command cancelled."
    assert boss.executed == ["research"]
