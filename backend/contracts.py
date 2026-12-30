from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Literal


class ToolCategory(str, Enum):
    RESEARCH = "research"
    BROWSER = "browser"
    COMPUTER = "computer"
    SYSTEM = "system"
    PRODUCTIVITY = "productivity"
    CODE = "code"


class PermissionClassification(str, Enum):
    READ_ONLY = "read_only"
    REVERSIBLE = "reversible"
    CONSEQUENTIAL = "consequential"
    DESTRUCTIVE = "destructive"


class PermissionPolicy(str, Enum):
    AUTOMATIC = "automatic"
    APPROVAL_REQUIRED = "approval_required"


ToolStatus = Literal["success", "failed", "partial"]


@dataclass(frozen=True)
class ToolResult:
    status: ToolStatus
    message: str
    data: Any = None
    error: str | None = None
    tool_name: str | None = None
    verification: dict[str, Any] | None = None

    @property
    def output(self):
        return self.data

    @property
    def structured_output(self):
        return self.data

    @property
    def succeeded(self):
        return self.status == "success"


# Compatibility with existing code and tests.
ExecutionResult = ToolResult


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameter_schema: dict[str, Any]
    category: ToolCategory
    permission: PermissionClassification
    executor: Callable[[dict[str, Any]], Any]
    cancellation_supported: bool = True
    verification_required: bool = False
    success_prefixes: tuple[str, ...] = ()
    validator: Callable[[dict[str, Any]], None] | None = None

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameter_schema,
            },
        }
