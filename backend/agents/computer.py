from backend.agents.base import BaseAgent
from backend.contracts import ToolResult
from backend.plan import Subtask


class ComputerAgent(BaseAgent):
    name = "computer"

    def execute(self, task: Subtask) -> ToolResult:
        if task.specialist != self.name:
            return ToolResult(
                "failed",
                "Computer agent received a task assigned to another specialist.",
                tool_name=self.name,
                error="Specialist mismatch.",
            )

        if task.actions:
            return self.execute_actions(task)

        return ToolResult(
            "failed",
            "The computer task has no executable actions.",
            tool_name=self.name,
            error="No computer actions were planned.",
        )
