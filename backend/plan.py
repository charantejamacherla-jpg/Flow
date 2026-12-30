from dataclasses import dataclass, field
from enum import Enum
from typing import Any
import uuid


class PlanStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    UNVERIFIED = "unverified"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class DependencyResult:
    source_task_id: str
    status: TaskStatus
    result_data: Any
    verification: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_task_id": self.source_task_id,
            "status": self.status.value,
            "result_data": self.result_data,
            "verification": dict(self.verification),
        }


@dataclass
class Subtask:
    id: str
    objective: str
    specialist: str
    allowed_tools: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)
    status: TaskStatus = TaskStatus.PENDING
    result: Any = None
    verification: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    attempts: int = 0
    max_attempts: int = 1
    dependency_results: list[DependencyResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "objective": self.objective,
            "specialist": self.specialist,
            "allowed_tools": list(self.allowed_tools),
            "dependencies": list(self.dependencies),
            "dependency_results": [
                result.to_dict() for result in self.dependency_results
            ],
            "actions": list(self.actions),
            "status": self.status.value,
            "result": self.result,
            "verification": dict(self.verification),
            "error": self.error,
            "attempts": self.attempts,
            "max_attempts": self.max_attempts,
        }


@dataclass
class TaskPlan:
    objective: str
    subtasks: list[Subtask] = field(default_factory=list)
    status: PlanStatus = PlanStatus.PENDING
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    final_response: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "objective": self.objective,
            "status": self.status.value,
            "subtasks": [subtask.to_dict() for subtask in self.subtasks],
            "final_response": self.final_response,
        }


class PlanValidationError(ValueError):
    pass


KNOWN_SPECIALISTS = frozenset({"research", "computer"})


def validate_plan(
    plan: TaskPlan,
    registry,
    allowed_specialists=KNOWN_SPECIALISTS,
) -> TaskPlan:
    if not isinstance(plan, TaskPlan):
        raise PlanValidationError("Expected a TaskPlan.")

    if not isinstance(plan.objective, str) or not plan.objective.strip():
        raise PlanValidationError("Plan objective is required.")

    if not isinstance(plan.subtasks, list):
        raise PlanValidationError("Plan subtasks must be a list.")

    task_ids = []
    for task in plan.subtasks:
        if not isinstance(task, Subtask):
            raise PlanValidationError("Plan contains an invalid subtask.")
        if not isinstance(task.id, str) or not task.id.strip():
            raise PlanValidationError("Subtask ID is required.")
        if task.id in task_ids:
            raise PlanValidationError(
                f"Duplicate subtask ID: {task.id}"
            )
        task_ids.append(task.id)

        if task.specialist not in allowed_specialists:
            raise PlanValidationError(
                f"Unknown specialist: {task.specialist}"
            )

        if not isinstance(task.allowed_tools, list):
            raise PlanValidationError(
                f"Allowed tools for {task.id} must be a list."
            )

        for tool_name in task.allowed_tools:
            if not isinstance(tool_name, str):
                raise PlanValidationError(
                    f"Invalid tool name in task {task.id}."
                )
            try:
                registry.lookup(tool_name)
            except Exception as error:
                raise PlanValidationError(
                    f"Unknown tool '{tool_name}' in task {task.id}."
                ) from error
        if not isinstance(task.actions, list):
            raise PlanValidationError(
                f"Actions for {task.id} must be a list."
            )
        for action in task.actions:
            if not isinstance(action, dict):
                raise PlanValidationError(
                    f"Task {task.id} contains an invalid action."
                )
            tool_name = action.get("tool")
            if not isinstance(tool_name, str):
                raise PlanValidationError(
                    f"Task {task.id} contains an action without a tool."
                )
            if tool_name not in task.allowed_tools:
                raise PlanValidationError(
                    f"Task {task.id} action uses unauthorized tool "
                    f"'{tool_name}'."
                )
            try:
                registry.lookup(tool_name)
            except Exception as error:
                raise PlanValidationError(
                    f"Unknown tool '{tool_name}' in task {task.id}."
                ) from error
            try:
                registry.validate_call(
                    {
                        "function": {
                            "name": tool_name,
                            "arguments": action.get("arguments", {}),
                        }
                    },
                    task.allowed_tools,
                )
            except (TypeError, ValueError) as error:
                raise PlanValidationError(
                    f"Invalid arguments for tool '{tool_name}' in task "
                    f"{task.id}: {error}"
                ) from error

        if task.specialist == "research":
            research_names = frozenset(
                definition.name
                for definition in registry.get_tools(categories=["research"])
            )
            if any(
                tool_name not in research_names
                for tool_name in task.allowed_tools
            ):
                raise PlanValidationError(
                    f"Research specialist received unauthorized tools "
                    f"in task {task.id}."
                )

        if task.specialist == "computer":
            computer_names = frozenset(
                definition.name
                for definition in registry.get_tools(categories=["computer", "browser"])
            )
            if any(
                tool_name not in computer_names
                for tool_name in task.allowed_tools
            ):
                raise PlanValidationError(
                    f"Computer specialist received unauthorized tools "
                    f"in task {task.id}."
                )

        if not isinstance(task.dependencies, list):
            raise PlanValidationError(
                f"Dependencies for {task.id} must be a list."
            )

    id_set = frozenset(task_ids)
    for task in plan.subtasks:
        for dependency in task.dependencies:
            if dependency not in id_set:
                raise PlanValidationError(
                    f"Task {task.id} has invalid dependency: {dependency}"
                )
            if dependency == task.id:
                raise PlanValidationError(
                    f"Circular dependency detected at task {task.id}."
                )

    graph = {
        task.id: list(task.dependencies)
        for task in plan.subtasks
    }
    visiting = set()
    visited = set()

    def visit(task_id):
        if task_id in visiting:
            raise PlanValidationError(
                f"Circular dependency detected at task {task_id}."
            )
        if task_id in visited:
            return
        visiting.add(task_id)
        for dependency in graph[task_id]:
            visit(dependency)
        visiting.remove(task_id)
        visited.add(task_id)

    for task_id in graph:
        visit(task_id)

    return plan


def topological_order(plan: TaskPlan) -> list[Subtask]:
    remaining = list(plan.subtasks)
    completed = set()
    ordered = []

    while remaining:
        ready = [
            task for task in remaining
            if all(
                dependency in completed
                for dependency in task.dependencies
            )
        ]
        if not ready:
            raise PlanValidationError(
                "Circular or invalid task dependencies."
            )
        for task in ready:
            ordered.append(task)
            completed.add(task.id)
            remaining.remove(task)

    return ordered
