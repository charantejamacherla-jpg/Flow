import os
import time
import subprocess
import shutil
from urllib.parse import quote_plus, urlparse

import win32gui

from backend.desktop import (
    focus_window,
    list_windows,
    get_desktop_info,
    move_mouse,
    click_mouse,
    type_text,
    press_key,
    hotkey,
    scroll_page,
)

from backend.screen import save_screenshot

from backend.research import (
    navigate_or_create_url_tab,
    search_web,
    read_webpage,
    inspect_current_page,
    click_page_element,
    search_current_page,
    scroll_current_page,
)
from backend.contracts import (
    ExecutionResult,
    PermissionClassification,
    ToolCategory,
    ToolDefinition,
)
from backend.tool_registry import TOOL_REGISTRY


APP_ALLOWLIST = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
}


def _type_text_tool(arguments):
    text = arguments.get("text")

    if not isinstance(text, str) or len(text) > 1000:
        return "Error: Invalid text or text exceeds 1000 characters."

    window = arguments.get("window_title")

    if window is not None:
        if not isinstance(window, str) or not window.strip():
            return "Error: Invalid target window."

        result = focus_window(window)

        if not result.startswith("Activated:"):
            return result

        time.sleep(0.3)

    return type_text(text)


def _list_windows_tool(_arguments):
    windows = list_windows()

    return (
        "Open windows:\n" + "\n".join(
            f"- {window['title']}" for window in windows
        )
        if windows else "No visible windows found."
    )


def _search_current_page_tool(arguments):
    outcome = search_current_page(arguments.get("query", ""))

    if not isinstance(outcome, dict):
        message = "Native website search returned an invalid result."
        return ExecutionResult("failed", message, error=message)

    status = outcome.get("status")
    detail = outcome.get("message", "No search result details were returned.")
    message = f"Native website search [{status}]: {detail}"
    evidence = outcome.get("evidence")

    if isinstance(evidence, list) and evidence:
        message += " Evidence: " + ", ".join(str(item) for item in evidence)

    error = outcome.get("error")
    if error:
        message += f" Error: {error}"

    if status == "search_completed":
        return ExecutionResult(
            "success",
            message,
            data=outcome,
            verification={"required": True, "confirmed": True},
        )

    if status == "search_attempted_unverified":
        return ExecutionResult(
            "partial",
            message,
            data=outcome,
            error="The website search was submitted but not verified.",
            verification={"required": True, "confirmed": False},
        )

    return ExecutionResult(
        "failed",
        message,
        data=outcome,
        error=str(error or detail),
        verification={"required": True, "confirmed": False},
    )


def _validate_search_youtube(arguments):
    query = arguments.get("query")
    if not isinstance(query, str) or not query.strip() or len(query) > 200:
        raise ValueError("Invalid YouTube query.")


def _validate_search_web(arguments):
    query = arguments.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Invalid search query.")
    amount = arguments.get("max_results", 3)
    if (
        not isinstance(amount, int)
        or isinstance(amount, bool)
        or not 1 <= amount <= 5
    ):
        raise ValueError("Search result count must be 1 to 5.")
    arguments["max_results"] = amount


def _validate_click_page_element(arguments):
    index = arguments.get("index")
    if not isinstance(index, int) or isinstance(index, bool) or index < 0:
        raise ValueError("Invalid page element index.")


def _validate_search_current_page(arguments):
    query = arguments.get("query")
    if not isinstance(query, str) or not query.strip() or len(query) > 500:
        raise ValueError("Invalid website search query.")


def _validate_scroll_current_page(arguments):
    amount = arguments.get("amount", 600)
    if (
        not isinstance(amount, int)
        or isinstance(amount, bool)
        or not 100 <= amount <= 2000
    ):
        raise ValueError("Website scroll amount must be 100 to 2000.")
    direction = arguments.get("direction", "down")
    if direction not in {"up", "down"}:
        raise ValueError("Invalid scroll direction.")


_TOOL_REGISTRATIONS = [
    ToolDefinition(
        "open_app", "Open an approved desktop application.",
        {"type": "object", "properties": {"app_name": {"type": "string", "enum": ["notepad", "calculator", "chrome"]}}, "required": ["app_name"]},
        ToolCategory.COMPUTER, PermissionClassification.REVERSIBLE,
        lambda arguments: open_app(arguments.get("app_name", "")),
        success_prefixes=("Activated:",),
        verification_required=True,
    ),
    ToolDefinition(
        "open_url", "Open a website URL in Chrome.",
        {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
        ToolCategory.BROWSER, PermissionClassification.REVERSIBLE,
        lambda arguments: open_url(arguments.get("url", "")),
        success_prefixes=("Opened in Flow Chrome:",),
        verification_required=True,
    ),
    ToolDefinition(
        "browser_search", "Search Google in Chrome.",
        {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
        ToolCategory.BROWSER, PermissionClassification.REVERSIBLE,
        lambda arguments: browser_search(arguments.get("query", "")),
        success_prefixes=("Opened in Flow Chrome:",),
        verification_required=True,
    ),
    ToolDefinition(
        "search_youtube", "Search YouTube and display its search results.",
        {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
        ToolCategory.BROWSER, PermissionClassification.REVERSIBLE,
        lambda arguments: search_youtube(arguments.get("query", "")),
        success_prefixes=("Opened in Flow Chrome:",),
        verification_required=True,
        validator=_validate_search_youtube,
    ),
    ToolDefinition(
        "focus_window", "Focus a desktop window.",
        {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]},
        ToolCategory.COMPUTER, PermissionClassification.REVERSIBLE,
        lambda arguments: (
            focus_window(arguments.get("title", ""))
            if isinstance(arguments.get("title", ""), str)
            and arguments.get("title", "").strip()
            else "Error: Window title is required."
        ),
        success_prefixes=("Activated:",),
        verification_required=True,
    ),
    ToolDefinition(
        "list_windows", "List visible desktop windows.",
        {"type": "object", "properties": {}},
        ToolCategory.COMPUTER, PermissionClassification.READ_ONLY,
        _list_windows_tool,
        success_prefixes=("Open windows:", "No visible windows found."),
        verification_required=True,
    ),
    ToolDefinition(
        "capture_screen", "Capture a screenshot.",
        {"type": "object", "properties": {}},
        ToolCategory.COMPUTER, PermissionClassification.REVERSIBLE,
        lambda _arguments: capture_screen(),
        success_prefixes=("Screenshot captured locally:",),
        verification_required=True,
    ),
    ToolDefinition(
        "get_desktop_info", "Get desktop information.",
        {"type": "object", "properties": {}},
        ToolCategory.COMPUTER, PermissionClassification.READ_ONLY,
        lambda _arguments: str(get_desktop_info()),
        success_prefixes=("{",),
        verification_required=True,
    ),
    ToolDefinition(
        "move_mouse", "Move the mouse.",
        {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}}, "required": ["x", "y"]},
        ToolCategory.COMPUTER, PermissionClassification.REVERSIBLE,
        lambda arguments: move_mouse(arguments.get("x"), arguments.get("y")),
        success_prefixes=("Mouse moved to ",),
        verification_required=True,
    ),
    ToolDefinition(
        "click_mouse", "Click at desktop coordinates.",
        {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}}, "required": ["x", "y"]},
        ToolCategory.COMPUTER, PermissionClassification.CONSEQUENTIAL,
        lambda arguments: click_mouse(arguments.get("x"), arguments.get("y")),
        success_prefixes=("Mouse click completed.",),
        verification_required=True,
    ),
    ToolDefinition(
        "type_text", "Type text into the focused window.",
        {"type": "object", "properties": {"text": {"type": "string"}, "window_title": {"type": "string"}}, "required": ["text"]},
        ToolCategory.COMPUTER, PermissionClassification.CONSEQUENTIAL,
        _type_text_tool,
        success_prefixes=("Text entered.",),
        verification_required=True,
    ),
    ToolDefinition(
        "press_key", "Press a keyboard key.",
        {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]},
        ToolCategory.COMPUTER, PermissionClassification.CONSEQUENTIAL,
        lambda arguments: press_key(arguments.get("key", "")),
        success_prefixes=("Pressed ",),
        verification_required=True,
    ),
    ToolDefinition(
        "hotkey", "Press a keyboard combination.",
        {"type": "object", "properties": {"keys": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 4}}, "required": ["keys"]},
        ToolCategory.COMPUTER, PermissionClassification.CONSEQUENTIAL,
        lambda arguments: (
            hotkey(*arguments["keys"])
            if isinstance(arguments.get("keys"), list)
            and 1 <= len(arguments["keys"]) <= 4
            else "Error: Provide between 1 and 4 keys."
        ),
        success_prefixes=("Keyboard shortcut executed:",),
        verification_required=True,
    ),
    ToolDefinition(
        "scroll_page", "Scroll the current page.",
        {"type": "object", "properties": {"direction": {"type": "string", "enum": ["up", "down"]}, "amount": {"type": "integer", "minimum": 1, "maximum": 20}}, "required": ["direction"]},
        ToolCategory.COMPUTER, PermissionClassification.REVERSIBLE,
        lambda arguments: scroll_page(arguments.get("direction", ""), arguments.get("amount", 3)),
        success_prefixes=("Scrolled ",),
        verification_required=True,
    ),
    ToolDefinition(
        "search_web", "Search the web for research.",
        {"type": "object", "properties": {"query": {"type": "string"}, "max_results": {"type": "integer", "minimum": 1, "maximum": 5}}, "required": ["query"]},
        ToolCategory.RESEARCH, PermissionClassification.READ_ONLY,
        lambda arguments: search_web(arguments.get("query", ""), arguments.get("max_results", 5)),
        success_prefixes=("GOOGLE SEARCH:",),
        verification_required=True,
        validator=_validate_search_web,
    ),
    ToolDefinition(
        "read_webpage", "Read a public webpage.",
        {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
        ToolCategory.RESEARCH, PermissionClassification.READ_ONLY,
        lambda arguments: read_webpage(arguments.get("url", "")),
        success_prefixes=("WEBPAGE:",),
        verification_required=True,
    ),
    ToolDefinition(
        "inspect_current_page", "Inspect the currently connected Chrome website.",
        {"type": "object", "properties": {}},
        ToolCategory.BROWSER, PermissionClassification.READ_ONLY,
        lambda _arguments: inspect_current_page(),
        success_prefixes=("{",),
        verification_required=True,
    ),
    ToolDefinition(
        "click_page_element", "Click a visible interactive element on the current website.",
        {"type": "object", "properties": {"index": {"type": "integer", "minimum": 0}}, "required": ["index"]},
        ToolCategory.BROWSER, PermissionClassification.CONSEQUENTIAL,
        lambda arguments: click_page_element(arguments.get("index")),
        success_prefixes=("Clicked:",),
        verification_required=True,
        validator=_validate_click_page_element,
    ),
    ToolDefinition(
        "search_current_page", "Search the selected Flow-owned website through its native search field.",
        {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
        ToolCategory.BROWSER, PermissionClassification.REVERSIBLE,
        _search_current_page_tool,
        success_prefixes=("Native website search [search_completed]:",),
        verification_required=True,
        validator=_validate_search_current_page,
    ),
    ToolDefinition(
        "scroll_current_page", "Scroll the currently connected website.",
        {"type": "object", "properties": {"direction": {"type": "string", "enum": ["up", "down"]}, "amount": {"type": "integer", "minimum": 100, "maximum": 2000}}, "required": ["direction"]},
        ToolCategory.BROWSER, PermissionClassification.REVERSIBLE,
        lambda arguments: scroll_current_page(
            arguments.get("direction", "down"),
            arguments.get("amount", 600),
        ),
        success_prefixes=("Scrolled ",),
        verification_required=True,
        validator=_validate_scroll_current_page,
    ),
]

for _definition in _TOOL_REGISTRATIONS:
    TOOL_REGISTRY.register(_definition)

TOOL_EXECUTORS = TOOL_REGISTRY.executors
TOOL_SUCCESS_PREFIXES = {
    name: definition.success_prefixes
    for name, definition in (
        (tool.name, tool) for tool in TOOL_REGISTRY.get_tools()
    )
}


def execute_tool_result(tool_name, arguments=None):
    return TOOL_REGISTRY.execute(tool_name, arguments)


def combine_execution_results(results):
    results = list(results)

    if not results:
        return ExecutionResult("success", "", data=[])

    completed = []

    for result in results:
        if result.succeeded:
            completed.append(result)
            continue

        message = result.message

        if completed:
            completed_messages = "\n".join(
                f"- {item.message}" for item in completed
            )
            message = (
                f"Completed actions:\n{completed_messages}\n"
                f"Action stopped: {result.message}"
            )

        return ExecutionResult(
            "partial" if completed else result.status,
            message,
            data=[
                item.data for item in completed
            ] + (
                [result.data]
                if result.data is not None
                else []
            ),
            error=result.error,
        )

    if any(result.status == "partial" for result in results):
        return ExecutionResult(
            "partial",
            "\n".join(result.message for result in results),
            data=[result.data for result in results],
            error=next(
                (result.error for result in results if result.error),
                None,
            ),
        )

    return ExecutionResult(
        "success",
        "\n".join(result.message for result in results),
        data=[result.data for result in results],
    )


def find_app_window(app_name):
    aliases = {
        "notepad": ("notepad",),
        "calculator": ("calculator",),
        "chrome": ("google chrome",),
    }

    accepted = aliases.get(app_name, (app_name,))

    for window in list_windows():
        title = window["title"].strip().lower()

        if any(
            title == alias or title.endswith(" - " + alias)
            for alias in accepted
        ):
            return window["title"]

    return None


def open_app(app_name):
    if not isinstance(app_name, str):
        return "Error: Invalid application name."

    app_name = app_name.lower().strip()

    if app_name not in ("notepad", "calculator", "chrome"):
        return "Error: Application is not in the approved application list."

    existing = find_app_window(app_name)

    if existing:
        return focus_window(existing)

    executable = APP_ALLOWLIST.get(app_name)

    if app_name == "chrome":
        paths = [
            os.path.expandvars(
                r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe"
            ),
            os.path.expandvars(
                r"%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe"
            ),
            os.path.expandvars(
                r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
            ),
        ]

        executable = shutil.which("chrome") or next(
            (p for p in paths if os.path.isfile(p)),
            None,
        )

    if not executable:
        return f"Error: {app_name} was not found."

    try:
        subprocess.Popen([executable])

        for _ in range(20):
            time.sleep(0.25)
            existing = find_app_window(app_name)

            if existing:
                return focus_window(existing)

        return f"{app_name.capitalize()} launched, but its window was not found."

    except Exception as error:
        return f"Error opening application: {error}"


def open_url(url, new_tab=False):
    if not isinstance(url, str) or not url.strip():
        return "Error: A URL is required."

    url = url.strip()

    if not url.startswith(("https://", "http://")):
        url = "https://" + url

    parsed = urlparse(url)

    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        return "Error: Invalid web address."

    try:
        navigate_or_create_url_tab(url)

        return f"Opened in Flow Chrome: {url}"

    except Exception as error:
        return f"Error opening URL: {error}"


def browser_search(query):
    if not isinstance(query, str) or not query.strip():
        return "Error: Search query is required."

    if len(query) > 500:
        return "Error: Search query is too long."

    url = (
        "https://www.google.com/search?q="
        + quote_plus(query.strip())
    )

    return open_url(url)


def search_youtube(query):
    if not isinstance(query, str) or not query.strip():
        return "Error: YouTube search query is required."

    query = query.strip()

    if len(query) > 200:
        return "Error: Search query is too long."

    search_url = (
        "https://www.youtube.com/results?search_query="
        + quote_plus(query)
    )

    return open_url(search_url)


def capture_screen():
    try:
        return f"Screenshot captured locally: {save_screenshot()}"
    except Exception as error:
        return f"Screenshot error: {error}"


def execute_tool(tool_name, arguments=None):
    return execute_tool_result(tool_name, arguments).message