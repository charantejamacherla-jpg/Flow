import copy
import json
import logging
import os
from typing import Callable, Iterable

from backend.cancellation import is_cancelled
from backend.contracts import (
    ExecutionResult,
    PermissionClassification,
    PermissionPolicy,
    ToolCategory,
    ToolDefinition,
    ToolResult,
)

logger = logging.getLogger(__name__)

DEFAULT_PERMISSION_POLICIES = {
    PermissionClassification.READ_ONLY: PermissionPolicy.AUTOMATIC,
    PermissionClassification.REVERSIBLE: PermissionPolicy.AUTOMATIC,
    PermissionClassification.CONSEQUENTIAL: PermissionPolicy.APPROVAL_REQUIRED,
    PermissionClassification.DESTRUCTIVE: PermissionPolicy.APPROVAL_REQUIRED,
}


class ToolRegistrationError(ValueError):
    pass


class UnknownToolError(ValueError):
    pass


class ToolRegistry:
    def __init__(self):
        self._definitions: dict[str, ToolDefinition] = {}
        self._executors: dict[str, Callable] = {}

    @property
    def executors(self):
        return self._executors

    def register(self, definition: ToolDefinition) -> None:
        if not isinstance(definition, ToolDefinition):
            raise ToolRegistrationError(
                "Tool registration requires a ToolDefinition."
            )

        if definition.name in self._definitions:
            raise ToolRegistrationError(
                f"Tool '{definition.name}' is already registered."
            )

        if not callable(definition.executor):
            raise ToolRegistrationError(
                f"Tool '{definition.name}' must have a callable executor."
            )

        self._definitions[definition.name] = definition
        self._executors[definition.name] = definition.executor

    def unregister(self, name: str) -> None:
        if name not in self._definitions:
            raise UnknownToolError(f"Tool '{name}' is not registered.")
        del self._definitions[name]
        del self._executors[name]

    def lookup(self, name: str) -> ToolDefinition:
        if not isinstance(name, str) or name not in self._definitions:
            display_name = name if isinstance(name, str) else repr(name)
            raise UnknownToolError(
                f"Tool '{display_name}' is not registered."
            )
        return self._definitions[name]

    def get_definition(self, name: str) -> ToolDefinition:
        return self.lookup(name)

    def get_names(self) -> frozenset[str]:
        return frozenset(self._definitions)

    def get_permission_policy(
        self,
        classification: PermissionClassification,
    ) -> PermissionPolicy:
        if not isinstance(classification, PermissionClassification):
            raise TypeError(
                "Permission policy requires a PermissionClassification."
            )

        setting_name = f"FLOW_PERMISSION_POLICY_{classification.name}"
        configured = os.environ.get(setting_name)
        if configured is None:
            return DEFAULT_PERMISSION_POLICIES[classification]

        try:
            return PermissionPolicy(configured.strip().lower())
        except ValueError:
            fallback = (
                DEFAULT_PERMISSION_POLICIES[classification]
                if classification == PermissionClassification.REVERSIBLE
                else PermissionPolicy.APPROVAL_REQUIRED
            )
            logger.warning(
                "Invalid value for %s; using %s.",
                setting_name,
                fallback.value,
            )
            return fallback

    def get_schemas(
        self,
        categories: Iterable[ToolCategory | str] | None = None,
        allowed_names: Iterable[str] | None = None,
    ) -> list[dict]:
        definitions = self.get_tools(
            categories=categories,
            allowed_names=allowed_names,
        )
        return [definition.to_openai_schema() for definition in definitions]

    def get_tools(
        self,
        categories: Iterable[ToolCategory | str] | None = None,
        allowed_names: Iterable[str] | None = None,
    ) -> list[ToolDefinition]:
        allowed = (
            frozenset(allowed_names)
            if allowed_names is not None
            else None
        )

        category_names = None
        if categories is not None:
            category_names = frozenset(
                category.value if isinstance(category, ToolCategory) else str(category)
                for category in categories
            )

        result = []
        for name, definition in self._definitions.items():
            if allowed is not None and name not in allowed:
                continue
            if (
                category_names is not None
                and definition.category.value not in category_names
            ):
                continue
            result.append(definition)
        return result

    def validate_parameters(
        self,
        name: str,
        arguments: dict,
    ) -> dict:
        definition = self.lookup(name)

        if not isinstance(arguments, dict):
            raise ValueError(
                "Error: Tool arguments must be an object."
            )

        arguments = copy.deepcopy(arguments)
        schema = definition.parameter_schema
        properties = schema.get("properties", {})

        missing = [
            key
            for key in schema.get("required", [])
            if key not in arguments
        ]
        if missing:
            raise ValueError(
                f"Tool '{name}' is missing required argument(s): "
                + ", ".join(missing)
            )

        for key, value in arguments.items():
            parameter = properties.get(key)
            if not isinstance(parameter, dict):
                continue

            expected = parameter.get("type")
            if expected == "string" and not isinstance(value, str):
                raise ValueError(
                    f"Invalid argument '{key}' for tool '{name}': "
                    "expected a string."
                )
            if expected == "integer" and (
                not isinstance(value, int) or isinstance(value, bool)
            ):
                raise ValueError(
                    f"Invalid argument '{key}' for tool '{name}': "
                    "expected an integer."
                )
            if expected == "array" and not isinstance(value, list):
                raise ValueError(
                    f"Invalid argument '{key}' for tool '{name}': "
                    "expected an array."
                )

            if "enum" in parameter and value not in parameter["enum"]:
                raise ValueError(
                    f"Invalid argument '{key}' for tool '{name}'."
                )

            if isinstance(value, int) and not isinstance(value, bool):
                if "minimum" in parameter and value < parameter["minimum"]:
                    raise ValueError(
                        f"Invalid argument '{key}' for tool '{name}'."
                    )
                if "maximum" in parameter and value > parameter["maximum"]:
                    raise ValueError(
                        f"Invalid argument '{key}' for tool '{name}'."
                    )

            if isinstance(value, list):
                if "minItems" in parameter and len(value) < parameter["minItems"]:
                    raise ValueError(
                        f"Invalid argument '{key}' for tool '{name}'."
                    )
                if "maxItems" in parameter and len(value) > parameter["maxItems"]:
                    raise ValueError(
                        f"Invalid argument '{key}' for tool '{name}'."
                    )

        if definition.validator is not None:
            definition.validator(arguments)

        return arguments

    def validate_call(
        self,
        call: dict,
        allowed_names: Iterable[str] | None = None,
    ) -> tuple[str, dict]:
        if not isinstance(call, dict):
            raise ValueError("Invalid tool call: expected an object.")

        function = call.get("function", {})
        if not isinstance(function, dict):
            raise ValueError("Invalid function definition.")

        name = function.get("name")
        arguments = function.get("arguments", {})

        if not isinstance(name, str):
            raise ValueError("Invalid tool call: function name is missing.")

        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError as error:
                raise ValueError(
                    f"Invalid arguments for tool '{name}': malformed JSON."
                ) from error

        allowed = (
            frozenset(allowed_names)
            if allowed_names is not None
            else self.get_names()
        )
        if name not in allowed:
            raise ValueError(f"Unsupported tool: {name}")
        if name not in self._definitions:
            raise UnknownToolError(f"Tool '{name}' is not registered.")
        if not isinstance(arguments, dict):
            raise ValueError(
                f"Invalid arguments for tool '{name}': expected an object."
            )

        arguments = self.validate_parameters(name, arguments)
        return name, arguments

    def execute(
        self,
        name: str,
        arguments: dict | None = None,
    ) -> ToolResult:
        if is_cancelled():
            message = "Command cancelled."
            return ToolResult(
                "failed",
                message,
                tool_name=name if isinstance(name, str) else None,
                error=message,
                verification={
                    "required": False,
                    "confirmed": False,
                    "reason": "cancelled",
                },
            )

        try:
            definition = self.lookup(name)
        except UnknownToolError as error:
            message = f"Error: {error}"
            return ToolResult(
                "failed",
                message,
                tool_name=name if isinstance(name, str) else None,
                error=message,
            )

        if not isinstance(arguments, dict):
            message = "Error: Tool arguments must be an object."
            return ToolResult(
                "failed",
                message,
                tool_name=name,
                error=message,
            )

        try:
            arguments = self.validate_parameters(name, arguments)
        except (ValueError, TypeError) as error:
            message = str(error)
            return ToolResult(
                "failed",
                message,
                tool_name=name,
                error=message,
            )

        try:
            executor = self._executors[name]
            execution = executor(arguments)
        except TimeoutError as error:
            message = f"Tool execution error: '{name}' timed out: {error}"
            return ToolResult(
                "failed",
                message,
                tool_name=name,
                error=message,
            )
        except Exception as error:
            message = f"Tool execution error: {error}"
            return ToolResult(
                "failed",
                message,
                tool_name=name,
                error=message,
            )

        if isinstance(execution, ExecutionResult):
            if execution.tool_name is not None:
                return execution
            return ExecutionResult(
                execution.status,
                execution.message,
                data=execution.data,
                error=execution.error,
                tool_name=name,
                verification=execution.verification,
            )

        message = str(execution)

        if message.startswith("Google requires verification."):
            return ExecutionResult(
                "partial",
                message,
                tool_name=name,
                error="Complete verification in the Flow Chrome window, then retry.",
                verification={
                    "required": True,
                    "confirmed": False,
                    "reason": "human_verification_required",
                },
            )

        if (
            name == "open_app"
            and "launched, but its window was not found" in message
        ):
            return ExecutionResult(
                "partial",
                message,
                data=message,
                tool_name=name,
                error="The application launched, but Flow could not confirm its window.",
                verification={
                    "required": True,
                    "confirmed": False,
                    "reason": "window_not_confirmed",
                },
            )

        if not message.startswith(definition.success_prefixes):
            return ExecutionResult(
                "failed",
                message,
                tool_name=name,
                error=message,
                verification={
                    "required": definition.verification_required,
                    "confirmed": False,
                },
            )

        return ExecutionResult(
            "success",
            message,
            data=message,
            tool_name=name,
            verification={
                "required": definition.verification_required,
                "confirmed": True,
            },
        )


TOOL_REGISTRY = ToolRegistry()
