from abc import ABC, abstractmethod
from typing import Any

from backend.cancellation import is_cancelled
from backend.contracts import ToolResult
from backend.plan import Subtask
from backend.tool_registry import TOOL_REGISTRY


class BaseAgent(ABC):
    name = "base"

    def __init__(self, registry=TOOL_REGISTRY, tool_executor=None):
        self.registry = registry
        self.tool_executor = tool_executor

    @abstractmethod
    def execute(self, task: Subtask) -> ToolResult:
        raise NotImplementedError

    def execute_actions(
        self,
        task: Subtask,
        default_max_attempts: int = 1,
    ) -> ToolResult:
        if is_cancelled():
            return ToolResult(
                "failed",
                "Command cancelled.",
                tool_name=self.name,
                error="Command cancelled.",
            )

        results = []
        verification_requirements = []

        def summarize_verification(status: str) -> dict[str, Any]:
            return {
                "required": any(verification_requirements),
                "confirmed": (
                    status == "success"
                    and bool(results)
                    and all(
                        result.status == "success"
                        and result.verification is not None
                        and result.verification.get("confirmed") is True
                        for result in results
                    )
                ),
                "partial_results": len(results),
            }

        for action in task.actions:
            if is_cancelled():
                return ToolResult(
                    "failed",
                    "Command cancelled.",
                    tool_name=self.name,
                    error="Command cancelled.",
                )

            if not isinstance(action, dict):
                return ToolResult(
                    "failed",
                    "Invalid action in specialist task.",
                    tool_name=self.name,
                    error="Action must be an object.",
                )

            name = action.get("tool")
            arguments = action.get("arguments", {})

            if name not in task.allowed_tools:
                return ToolResult(
                    "failed",
                    f"Tool '{name}' is not allowed for task '{task.id}'.",
                    tool_name=self.name,
                    error="Unauthorized tool assignment.",
                )

            try:
                name, arguments = self.registry.validate_call(
                    {"function": {"name": name, "arguments": arguments}},
                    task.allowed_tools,
                )
            except ValueError as error:
                return ToolResult(
                    "failed",
                    str(error),
                    tool_name=name if isinstance(name, str) else self.name,
                    error=str(error),
                )

            definition = self.registry.lookup(name)
            if self.tool_executor is not None:
                result = self.tool_executor(name, arguments)
            else:
                result = self.registry.execute(name, arguments)
            results.append(result)
            verification_requirements.append(
                definition.verification_required
                or (
                    result.verification is not None
                    and result.verification.get("required") is True
                )
            )
            if not result.succeeded:
                from backend.tools import combine_execution_results
                combined = combine_execution_results(results)
                return ToolResult(
                    combined.status,
                    combined.message,
                    data=combined.data,
                    tool_name=self.name,
                    error=combined.error,
                    verification=summarize_verification(combined.status),
                )

        from backend.tools import combine_execution_results
        combined = combine_execution_results(results)
        return ToolResult(
            combined.status,
            combined.message,
            data=combined.data,
            tool_name=self.name,
            error=combined.error,
            verification=summarize_verification(combined.status),
        )
