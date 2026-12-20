
import os
import time
import subprocess
import shutil
from urllib.parse import quote_plus, urlparse

from core.desktop import (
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

from core.screen import save_screenshot
from core.research import (
    search_web,
    read_webpage,
    ensure_research_chrome,
    create_tab,
    CDPConnection,
)


APP_ALLOWLIST = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
}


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


def open_url(url):
    if not isinstance(url, str) or not url.strip():
        return "Error: A URL is required."

    url = url.strip()

    if not url.startswith(("https://", "http://")):
        url = "https://" + url

    parsed = urlparse(url)

    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        return "Error: Invalid web address."

    result = open_app("chrome")

    if result.startswith("Error:"):
        return result

    try:
        time.sleep(0.3)

        # Open a new tab instead of replacing the current page.
        hotkey("ctrl", "t")
        time.sleep(0.15)

        type_text(url)
        press_key("enter")

        return f"Opened in a new Chrome tab: {url}"

    except Exception as error:
        return f"Error opening new tab: {error}"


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

def play_youtube(query):
    if not isinstance(query, str) or not query.strip():
        return "Error: YouTube search query is required."

    query = query.strip()

    if len(query) > 200:
        return "Error: Search query is too long."

    connection = None

    try:
        ensure_research_chrome()

        search_url = (
            "https://www.youtube.com/results?search_query="
            + quote_plus(query)
        )

        tab = create_tab(search_url)

        connection = CDPConnection(
            tab["webSocketDebuggerUrl"]
        )

        connection.command("Page.enable")

        video = None

        for _ in range(20):
            time.sleep(0.5)

            video = connection.evaluate("""
                (() => {
                    const a = document.querySelector('a#video-title');

                    if (!a || !a.href) return null;

                    return {
                        url: a.href,
                        title: a.title || a.textContent.trim()
                    };
                })()
            """)

            if video and video.get("url"):
                break

        if not video:
            return "No YouTube video results found."

        video_url = video["url"]
        parsed = urlparse(video_url)

        if (
            parsed.hostname not in ("www.youtube.com", "youtube.com")
            or not parsed.path.startswith("/watch")
        ):
            return "Invalid YouTube video result."

        connection.command(
            "Page.navigate",
            {"url": video_url}
        )

        player_ready = False

        for _ in range(30):
            time.sleep(0.5)

            player_ready = connection.evaluate("""
                (() => {
                    const video = document.querySelector('video');

                    return !!video &&
                           video.readyState >= 2 &&
                           video.error === null;
                })()
            """)

            if player_ready:
                break

        if not player_ready:
            status = "Video opened, but the player is not ready."
        else:
            playback = connection.evaluate("""
                (() => {
                    const video = document.querySelector('video');

                    if (!video) return 'NO_VIDEO';

                    return video.paused
                        ? 'PAUSED'
                        : 'PLAYING';
                })()
            """)

            if playback == "PLAYING":
                status = "Playback started."
            else:
                status = (
                    "Video opened. Chrome may require you to "
                    "press Play manually."
                )

        return (
            f"{status}\n"
            f"Video: {video['title']}\n"
            f"URL: {video_url}"
        )

    except Exception as error:
        return f"YouTube playback error: {error}"

    finally:
        if connection:
            connection.close()

def capture_screen():
    try:
        return f"Screenshot captured locally: {save_screenshot()}"
    except Exception as error:
        return f"Screenshot error: {error}"


def execute_tool(tool_name, arguments=None):
    if not isinstance(arguments, dict):
        return "Error: Tool arguments must be an object."

    try:
        if tool_name == "open_app":
            return open_app(arguments.get("app_name", ""))

        if tool_name == "open_url":
            return open_url(arguments.get("url", ""))

        if tool_name == "browser_search":
            return browser_search(arguments.get("query", ""))
        
        if tool_name == "play_youtube":
            return play_youtube(arguments.get("query", ""))

        if tool_name == "focus_window":
            title = arguments.get("title", "")

            if not isinstance(title, str) or not title.strip():
                return "Error: Window title is required."

            return focus_window(title)

        if tool_name == "list_windows":
            windows = list_windows()

            return (
                "Open windows:\n" + "\n".join(
                    f"- {w['title']}" for w in windows
                )
                if windows else "No visible windows found."
            )

        if tool_name == "capture_screen":
            return capture_screen()

        if tool_name == "get_desktop_info":
            return str(get_desktop_info())

        if tool_name == "move_mouse":
            return move_mouse(
                arguments.get("x"),
                arguments.get("y"),
            )

        if tool_name == "click_mouse":
            return click_mouse(
                arguments.get("x"),
                arguments.get("y"),
            )

        if tool_name == "type_text":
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

        if tool_name == "press_key":
            return press_key(arguments.get("key", ""))

        if tool_name == "hotkey":
            keys = arguments.get("keys")

            if not isinstance(keys, list) or not 1 <= len(keys) <= 4:
                return "Error: Provide between 1 and 4 keys."

            return hotkey(*keys)

        if tool_name == "scroll_page":
            return scroll_page(
                arguments.get("direction", ""),
                arguments.get("amount", 3),
            )

        if tool_name == "search_web":
            query = arguments.get("query", "")
            max_results = arguments.get("max_results", 5)

            return search_web(query, max_results)

        if tool_name == "read_webpage":
            return read_webpage(arguments.get("url", ""))

        return f"Error: Tool '{tool_name}' is not registered."

    except Exception as error:
        return f"Tool execution error: {error}"
