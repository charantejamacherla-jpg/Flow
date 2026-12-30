from backend.agents.base import BaseAgent
from backend.contracts import ToolResult
from backend.plan import Subtask


class ResearchAgent(BaseAgent):
    name = "research"

    def execute(self, task: Subtask) -> ToolResult:
        if task.specialist != self.name:
            return ToolResult(
                "failed",
                "Research agent received a task assigned to another specialist.",
                tool_name=self.name,
                error="Specialist mismatch.",
            )

        if task.actions:
            return self.execute_actions(task)

        # This agent can later receive model-generated research steps.
        # At Stage 2 it executes only registry-approved planned actions.
        return ToolResult(
            "failed",
            "The research task has no executable actions.",
            tool_name=self.name,
            error="No research actions were planned.",
        )
